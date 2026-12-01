"""Persist intent before external effects; never retry an uncertain device command."""

from base64 import b32encode
from datetime import datetime, timedelta, timezone
import hashlib
import json
import secrets
from uuid import UUID, uuid4

from sqlalchemy import exists, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.device_telemetry import locker_item
from app.integrations import (AnalysisInput, AnalysisResult, DeviceGateway, FeatureAnalyzer, ImageStore,
                              IntegrationError, validate_jpeg)
from app.models import Category, DeviceCommand, FoundItem, ItemImage, Kiosk, Locker, Registration, ReturnCode, StorageAssignment, now
from app.errors import BusinessError
from app.kiosk_operations import require_operational

# 40 bits of entropy rendered as 8 unpadded base32 characters, typed on a kiosk keyboard.
RETURN_CODE_BYTES = 5


def registration(session: Session, registration_id: UUID) -> Registration:
    value = session.get(Registration, registration_id)
    if value is None:
        raise BusinessError("REGISTRATION_NOT_FOUND", 404)
    return value


def kiosk(session: Session, kiosk_id: UUID) -> Kiosk:
    value = session.get(Kiosk, kiosk_id)
    if value is None:
        raise BusinessError("KIOSK_NOT_FOUND", 404)
    return value


def images(session: Session, registration_id: UUID) -> list[ItemImage]:
    return list(session.scalars(select(ItemImage).where(ItemImage.registration_id == registration_id).order_by(ItemImage.shot_order)))


def claim(session: Session, registration_id: UUID, allowed: tuple[str, ...], target: str) -> Registration:
    result = session.execute(update(Registration).where(Registration.id == registration_id,
                            Registration.status.in_(allowed)).values(status=target))
    if result.rowcount != 1:
        session.rollback()
        registration(session, registration_id)
        raise BusinessError("INVALID_REGISTRATION_STATE")
    return registration(session, registration_id)


def create_registration(session: Session, kiosk_id: UUID, category_id: UUID | None, description: str | None,
                        *, found_location: str | None = None) -> Registration:
    kiosk(session, kiosk_id)
    require_operational(session, kiosk_id)
    if category_id is not None and session.get(Category, category_id) is None:
        raise BusinessError("CATEGORY_NOT_FOUND", 404)
    value = Registration(kiosk_id=kiosk_id, primary_category_id=category_id, secondary_description=description,
                         found_location=found_location)
    session.add(value)
    session.commit()
    return value


def capture(session: Session, registration_id: UUID, shot: int, gateway: DeviceGateway, store: ImageStore, *, ttl: int, max_bytes: int) -> ItemImage:
    if shot not in (1, 2):
        raise BusinessError("INVALID_SHOT_ORDER", 422)
    require_operational(session, registration(session, registration_id).kiosk_id)
    # The existing frontend sends the same POST for a deliberate retake. Claim before
    # reading the current photo so an in-flight capture/analysis/open cannot be replaced.
    reg = claim(session, registration_id, ("draft", "ready"), "capturing")
    current = images(session, registration_id)
    existing = next((image for image in current if image.shot_order == shot), None)
    if existing is None and len(current) != shot - 1:
        session.rollback()
        raise BusinessError("SHOT_OUT_OF_ORDER")
    # Send the value we persisted, not a reloaded one. Commands must stay timezone-aware
    # for the device regardless of how the database returns timestamps.
    expires_at = now() + timedelta(seconds=ttl)
    command = DeviceCommand(command_id=str(uuid4()), registration_id=registration_id, action="capture",
                            shot_order=shot, expires_at=expires_at)
    session.add(command)
    session.commit()
    # IDs and intent have been committed before the first external call.
    try:
        jpeg = gateway.capture(reg.kiosk_id, command.command_id, registration_id, expires_at, shot)
        validate_jpeg(jpeg, max_bytes)
        received = now()
        key = f"registrations/{registration_id}/{command.command_id}.jpg"
        store.put(key, jpeg)
    except IntegrationError as error:
        command.status = "unknown" if error.uncertain else "failed"
        command.error_code = error.code
        reg.status = "blocked"
        session.commit()
        raise
    # Keep the previous image usable until the new object is fully stored. Each command
    # has its own key, so the next preview URL cannot reuse the browser's old image cache.
    value = existing if existing is not None else ItemImage(registration_id=registration_id, shot_order=shot)
    value.capture_command_id = command.command_id
    value.object_key = key
    value.byte_size = len(jpeg)
    value.received_at = received
    session.add(value)
    command.status = "succeeded"
    reg.status = "draft"
    reg.analysis_status = "pending"
    reg.analysis_input_image_ids = None
    reg.analysis_features = None
    reg.analysis_progress = None
    session.commit()
    return value


# A worker may overshoot the analysis deadline slightly before it writes the outcome.
ANALYSIS_GRACE = timedelta(seconds=10)


def analysis_moment(progress: dict | None, field: str) -> datetime | None:
    moment = (progress or {}).get(field)
    if not isinstance(moment, str):
        return None
    try:
        parsed = datetime.fromisoformat(moment)
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def analysis_elapsed_ms(progress: dict | None) -> int | None:
    started = analysis_moment(progress, "started_at")
    if started is None:
        return None
    finished = analysis_moment(progress, "finished_at") or now()
    return max(0, int((finished - started).total_seconds() * 1000))


def expire_stale_analysis(session: Session, registration_id: UUID) -> None:
    """Release a registration whose analysis worker never finished, so the user can retry.

    A missing deadline means the row predates recorded progress, and a synchronous analysis cannot
    outlive the process that served it. Either way no worker is coming, and leaving the row in
    `analyzing/running` blocks the registration until it expires out of the flow entirely.
    """
    reg = session.get(Registration, registration_id)
    if reg is None or reg.analysis_status != "running":
        return
    deadline = analysis_moment(reg.analysis_progress, "deadline_at")
    if deadline is not None and deadline > now():
        return
    fail_analysis(session, reg, "ANALYSIS_TIMED_OUT")


def fail_analysis(session: Session, reg: Registration, code: str) -> None:
    reg.analysis_status = "failed"
    reg.status = "draft"
    reg.analysis_features = None
    reg.analysis_progress = {**(reg.analysis_progress or {}), "stage": "failed",
                             "error_code": code, "finished_at": now().isoformat()}
    session.commit()


def record_analysis_stage(session: Session, reg: Registration, stage: str, attempt: int = 0) -> None:
    """Store the current stage so a polling client can say what the server is doing."""
    reg.analysis_progress = {**(reg.analysis_progress or {}), "stage": stage, "attempt": attempt}
    session.commit()


def start_analysis(session: Session, registration_id: UUID, budget_seconds: float) -> Registration | None:
    """Claim the registration for analysis. None means a stored success already answers the call."""
    expire_stale_analysis(session, registration_id)
    reg = registration(session, registration_id)
    require_operational(session, reg.kiosk_id)
    if reg.status == "ready" and reg.analysis_status == "succeeded":
        return None
    reg = claim(session, registration_id, ("draft",), "analyzing")
    current = images(session, registration_id)
    if [image.shot_order for image in current] != [1, 2]:
        session.rollback()
        raise BusinessError("TWO_IMAGES_REQUIRED")
    started = now()
    reg.analysis_status = "running"
    reg.analysis_input_image_ids = [str(image.id) for image in current]
    reg.analysis_features = None
    reg.analysis_progress = {
        "stage": "queued", "attempt": 0, "started_at": started.isoformat(),
        "deadline_at": (started + timedelta(seconds=budget_seconds) + ANALYSIS_GRACE).isoformat(),
        "error_code": None,
    }
    session.commit()
    return reg


def run_analysis(session: Session, registration_id: UUID, analyzer: FeatureAnalyzer,
                 store: ImageStore) -> Registration:
    """Analyze a claimed registration. The caller owns the claim; this owns the outcome."""
    reg = registration(session, registration_id)
    current = images(session, registration_id)
    ids = tuple(image.id for image in current)
    keys = [image.object_key for image in current]
    try:
        inputs = tuple(AnalysisInput(image_id=value, jpeg=store.read(key)) for value, key in zip(ids, keys))
        result = analyzer.analyze(registration_id, inputs)
        if not isinstance(result, AnalysisResult) or result.image_ids != ids or not isinstance(result.features, dict) or not result.features:
            raise IntegrationError("INVALID_ANALYSIS_RESULT")
        try:
            # Only this serialization check normalizes its failures. Nesting deeper than the
            # encoder can walk raises RecursionError instead of ValueError/TypeError, and an
            # unstored result must not leave the registration stuck in analyzing/running.
            json.dumps(result.features, allow_nan=False)
        except (ValueError, TypeError, RecursionError):
            raise IntegrationError("INVALID_ANALYSIS_RESULT") from None
    except IntegrationError as error:
        fail_analysis(session, reg, error.code)
        raise
    reg.analysis_features = result.features
    reg.analysis_status = "succeeded"
    reg.status = "ready"
    reg.analysis_progress = {**(reg.analysis_progress or {}), "stage": "succeeded",
                             "error_code": None, "finished_at": now().isoformat()}
    session.commit()
    return reg


def assignment_for(session: Session, registration_id: UUID) -> StorageAssignment | None:
    return session.scalar(select(StorageAssignment).join(FoundItem).where(
        FoundItem.registration_id == registration_id, StorageAssignment.ended_at.is_(None)))


def open_deposit(session: Session, registration_id: UUID, gateway: DeviceGateway, *, ttl: int) -> StorageAssignment:
    reg = registration(session, registration_id)
    require_operational(session, reg.kiosk_id)
    if reg.status in ("awaiting_deposit", "stored"):
        return assignment_for(session, registration_id)
    reg = claim(session, registration_id, ("ready",), "opening")
    current = images(session, registration_id)
    if (reg.analysis_status != "succeeded" or [image.shot_order for image in current] != [1, 2]
            or reg.analysis_input_image_ids != [str(image.id) for image in current]):
        session.rollback()
        raise BusinessError("ANALYSIS_REQUIRED")
    # Serialize allocation within a kiosk before taking a fresh availability snapshot.
    # Locking only a candidate row can see a stale NOT EXISTS result when another
    # transaction commits its reservation between the snapshot and row lock.
    session.execute(select(Kiosk.id).where(Kiosk.id == reg.kiosk_id).with_for_update()).scalar_one()
    # Partial UNIQUE indexes remain the final guard against out-of-band writers.
    locker = session.scalar(select(Locker).where(Locker.kiosk_id == reg.kiosk_id, ~exists().where(
        StorageAssignment.locker_id == Locker.id, StorageAssignment.ended_at.is_(None)))
        .order_by(Locker.locker_number).limit(1).with_for_update(skip_locked=True))
    if locker is None:
        session.rollback()
        raise BusinessError("NO_AVAILABLE_LOCKER")
    item = FoundItem(registration_id=registration_id)
    session.add(item)
    session.flush()
    assignment = StorageAssignment(found_item_id=item.id, locker_id=locker.id)
    session.add(assignment)
    try:
        session.flush()
        expires_at = now() + timedelta(seconds=ttl)
        command = DeviceCommand(command_id=str(uuid4()), registration_id=registration_id, action="open",
                                storage_assignment_id=assignment.id, expires_at=expires_at)
        session.add(command)
        session.commit()
    except IntegrityError:
        session.rollback()
        raise BusinessError("ALLOCATION_CONFLICT") from None
    try:
        gateway.open(reg.kiosk_id, locker.locker_number, command.command_id, expires_at)
    except IntegrationError as error:
        command.status = "unknown" if error.uncertain else "failed"
        command.error_code = error.code
        reg.status = "blocked"
        # Keep the assignment until a recovery policy is agreed, including explicit failures.
        session.commit()
        raise
    command.status = "succeeded"
    assignment.status = "awaiting_deposit"
    reg.status = "awaiting_deposit"
    session.commit()
    return assignment


def complete_deposit(session: Session, registration_id: UUID, gateway: DeviceGateway) -> StorageAssignment:
    reg = registration(session, registration_id)
    require_operational(session, reg.kiosk_id, lock=False)
    assignment = assignment_for(session, registration_id)
    if reg.status == "stored":
        return assignment
    if reg.status != "awaiting_deposit" or assignment is None or assignment.status != "awaiting_deposit":
        raise BusinessError("DEPOSIT_NOT_OPENED")
    locker = session.get(Locker, assignment.locker_id)
    door = gateway.door(reg.kiosk_id, locker.locker_number)
    require_operational(session, reg.kiosk_id)
    if door != "closed":
        raise BusinessError("DOOR_NOT_CLOSED")
    # An empty locker contradicts the deposit the user just declared. The device says so again a
    # second later as ITEM_NOT_DEPOSITED, which would otherwise land behind a finished screen.
    # Nothing is written: the registration stays awaiting_deposit and reopen_deposit can run.
    if reported_item(session, locker, assignment) == "empty":
        raise BusinessError("ITEM_NOT_DETECTED")
    # The API call itself is the explicit user confirmation. A sensor poll never completes a deposit.
    # Reload under a row lock after the sensor call. Two completion requests must
    # preserve the first deposited_at rather than overwrite it from stale objects.
    reg = session.scalar(select(Registration).where(Registration.id == registration_id)
                         .with_for_update().execution_options(populate_existing=True))
    if reg.status == "stored":
        session.rollback()
        return assignment_for(session, registration_id)
    if reg.status != "awaiting_deposit":
        session.rollback()
        raise BusinessError("DEPOSIT_NOT_OPENED")
    session.refresh(assignment)
    reg.status = "stored"
    assignment.status = "stored"
    assignment.deposited_at = assignment.deposited_at or now()
    session.get(FoundItem, assignment.found_item_id).status = "stored"
    session.commit()
    return assignment


def as_utc(value: datetime) -> datetime:
    """SQLite hands back naive datetimes even for timezone-aware columns."""
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def normalize_return_code(code: str) -> str:
    """Kiosk keyboards produce spacing and case noise; the stored hash sees one canonical form."""
    return "".join(code.split()).replace("-", "").upper()


def hash_return_code(code: str) -> str:
    return hashlib.sha256(normalize_return_code(code).encode()).hexdigest()


def found_item(session: Session, found_item_id: UUID) -> FoundItem:
    value = session.get(FoundItem, found_item_id)
    if value is None:
        raise BusinessError("ITEM_NOT_FOUND", 404)
    return value


def latest_assignment(session: Session, found_item_id: UUID) -> StorageAssignment | None:
    """The active assignment, falling back to the most recent ended one so pickups can be replayed."""
    return session.scalar(select(StorageAssignment).where(StorageAssignment.found_item_id == found_item_id)
                          .order_by(StorageAssignment.ended_at.is_(None).desc(), StorageAssignment.created_at.desc())
                          .limit(1))


def issue_return_code(session: Session, found_item_id: UUID, *, ttl: int) -> tuple[str, ReturnCode]:
    """Mint a code for a stored item. The plaintext is returned once and never stored.

    The public API checks and claims a successful ownership attempt before calling this service.
    """
    item = found_item(session, found_item_id)
    if item.status != "stored":
        raise BusinessError("ITEM_NOT_STORED")
    require_operational(session, registration(session, item.registration_id).kiosk_id)
    # Reissuing invalidates any earlier code so only one can open the locker.
    session.execute(update(ReturnCode).where(ReturnCode.found_item_id == found_item_id,
                    ReturnCode.status.in_(("active", "opening"))).values(status="revoked"))
    code = b32encode(secrets.token_bytes(RETURN_CODE_BYTES)).decode().rstrip("=")
    record = ReturnCode(found_item_id=found_item_id, code_hash=hash_return_code(code),
                        expires_at=now() + timedelta(seconds=ttl))
    session.add(record)
    try:
        session.commit()
    except IntegrityError:
        session.rollback()
        raise BusinessError("RETURN_CODE_CONFLICT") from None
    return code, record


def open_pickup(session: Session, code: str, kiosk_id: UUID, gateway: DeviceGateway, *, ttl: int) -> StorageAssignment:
    record = session.scalar(select(ReturnCode).where(ReturnCode.code_hash == hash_return_code(code)))
    if record is None:
        raise BusinessError("RETURN_CODE_NOT_FOUND", 404)
    item = found_item(session, record.found_item_id)
    assignment = latest_assignment(session, item.id)
    if assignment is None:
        raise BusinessError("ITEM_NOT_STORED")
    locker = session.get(Locker, assignment.locker_id)
    # The code names one locker in one kiosk. This is a target check, not caller authentication.
    if locker.kiosk_id != kiosk_id:
        raise BusinessError("RETURN_CODE_WRONG_KIOSK")
    require_operational(session, kiosk_id)
    # A completed open is replayed rather than opening the door a second time.
    if assignment.status == "awaiting_pickup":
        return assignment
    # ITEM_MISSING revokes unspent codes. Report the business reason before the generic code
    # state so a stolen item is consistently refused as no longer stored.
    if item.status == "missing" or assignment.status == "missing":
        raise BusinessError("ITEM_NOT_STORED")
    if record.status == "used":
        raise BusinessError("RETURN_CODE_ALREADY_USED")
    if record.status in ("locked", "revoked"):
        raise BusinessError("RETURN_CODE_UNUSABLE")
    if as_utc(record.expires_at) <= now():
        raise BusinessError("RETURN_CODE_EXPIRED")
    if item.status != "stored" or assignment.status != "stored":
        raise BusinessError("ITEM_NOT_STORED")
    # Claim the code conditionally so two concurrent submissions cannot both reach the device.
    claimed = session.execute(update(ReturnCode).where(ReturnCode.id == record.id, ReturnCode.status == "active")
                              .values(status="opening"))
    if claimed.rowcount != 1:
        session.rollback()
        raise BusinessError("RETURN_CODE_IN_PROGRESS")
    expires_at = now() + timedelta(seconds=ttl)
    command = DeviceCommand(command_id=str(uuid4()), registration_id=item.registration_id, action="pickup_open",
                            storage_assignment_id=assignment.id, expires_at=expires_at)
    session.add(command)
    session.commit()
    # The claim and the command are committed before the first external call.
    try:
        gateway.open(locker.kiosk_id, locker.locker_number, command.command_id, expires_at)
    except IntegrationError as error:
        command.status = "unknown" if error.uncertain else "failed"
        command.error_code = error.code
        # 규약: 명확한 실패는 코드를 그대로 두어 다시 시도할 수 있게 한다.
        # 결과 불명은 문이 이미 열렸을 수 있으므로 같은 코드로 재개방하지 않는다.
        if error.uncertain:
            record.status = "locked"
        else:
            record.status = "active"
            record.failed_attempts += 1
        session.commit()
        raise
    # The device call ran outside the transaction. ITEM_MISSING may have closed this assignment
    # and revoked its opening code while we were waiting, so refresh before writing the success
    # path. A stale ORM object must never resurrect a stolen item as awaiting_pickup.
    session.refresh(item)
    session.refresh(assignment)
    session.refresh(record)
    if item.status == "missing" or assignment.status == "missing":
        command.status = "succeeded"
        session.commit()
        raise BusinessError("ITEM_NOT_STORED")
    command.status = "succeeded"
    record.status = "used"
    record.used_at = now()
    assignment.status = "awaiting_pickup"
    session.commit()
    return assignment


def last_open_at(session: Session, assignment_id: UUID) -> datetime | None:
    """When this assignment's locker door was last opened. None when no open ever succeeded.

    Both deposit (`open`) and pickup (`pickup_open`) count, and a reopen counts as the newest:
    what the locker reported before the door last opened describes a moment the user has
    already been told to correct.
    """
    value = session.scalar(select(DeviceCommand.created_at)
                           .where(DeviceCommand.storage_assignment_id == assignment_id,
                                  DeviceCommand.action.in_(("open", "pickup_open")),
                                  DeviceCommand.status == "succeeded")
                           .order_by(DeviceCommand.created_at.desc()).limit(1))
    return None if value is None else as_utc(value)


def reported_item(session: Session, locker: Locker, assignment: StorageAssignment) -> str | None:
    """What this locker says it holds right now, or None when no reading may answer (D03/D06)."""
    return locker_item(session, locker.kiosk_id, locker.locker_number,
                       since=last_open_at(session, assignment.id))


def open_command(session: Session, registration_id: UUID, assignment: StorageAssignment,
                 action: str, *, ttl: int) -> tuple[DeviceCommand, datetime]:
    """Persist the intent to open before the device is touched, as every open path does."""
    expires_at = now() + timedelta(seconds=ttl)
    command = DeviceCommand(command_id=str(uuid4()), registration_id=registration_id, action=action,
                            storage_assignment_id=assignment.id, expires_at=expires_at)
    session.add(command)
    session.commit()
    return command, expires_at


def send_open(session: Session, command: DeviceCommand, locker: Locker, expires_at: datetime,
              gateway: DeviceGateway) -> None:
    """Open one locker for a command already committed, recording how the attempt ended.

    Business state is left exactly as it was: the user is still mid-deposit or mid-pickup, and
    a failed reopen must leave them able to ask again rather than stranding the assignment.
    """
    try:
        gateway.open(locker.kiosk_id, locker.locker_number, command.command_id, expires_at)
    except IntegrationError as error:
        command.status = "unknown" if error.uncertain else "failed"
        command.error_code = error.code
        session.commit()
        raise
    command.status = "succeeded"
    session.commit()


def reopen_deposit(session: Session, registration_id: UUID, gateway: DeviceGateway, *,
                   ttl: int) -> StorageAssignment:
    """Open the same locker again so the user can put the item in after a refused completion."""
    reg = registration(session, registration_id)
    require_operational(session, reg.kiosk_id)
    assignment = assignment_for(session, registration_id)
    if reg.status != "awaiting_deposit" or assignment is None or assignment.status != "awaiting_deposit":
        raise BusinessError("DEPOSIT_NOT_OPENED")
    locker = session.get(Locker, assignment.locker_id)
    command, expires_at = open_command(session, registration_id, assignment, "open", ttl=ttl)
    send_open(session, command, locker, expires_at, gateway)
    return assignment


def reopen_pickup(session: Session, found_item_id: UUID, gateway: DeviceGateway, *,
                  ttl: int) -> StorageAssignment:
    """Open the same locker again after a refused pickup completion.

    The return code is not involved: it was spent on the first open and stays spent. Only an
    assignment already waiting for this pickup can be reopened, so a used code cannot be
    replayed through here.
    """
    item = found_item(session, found_item_id)
    require_operational(session, registration(session, item.registration_id).kiosk_id)
    assignment = latest_assignment(session, found_item_id)
    if assignment is None or assignment.status != "awaiting_pickup":
        raise BusinessError("PICKUP_NOT_OPENED")
    locker = session.get(Locker, assignment.locker_id)
    command, expires_at = open_command(session, item.registration_id, assignment, "pickup_open", ttl=ttl)
    send_open(session, command, locker, expires_at, gateway)
    return assignment


def complete_pickup(session: Session, found_item_id: UUID, gateway: DeviceGateway) -> StorageAssignment:
    item = found_item(session, found_item_id)
    require_operational(session, registration(session, item.registration_id).kiosk_id, lock=False)
    assignment = latest_assignment(session, found_item_id)
    if item.status == "retrieved":
        return assignment
    if assignment is None or assignment.status != "awaiting_pickup":
        raise BusinessError("PICKUP_NOT_OPENED")
    locker = session.get(Locker, assignment.locker_id)
    door = gateway.door(locker.kiosk_id, locker.locker_number)
    require_operational(session, locker.kiosk_id)
    if door != "closed":
        raise BusinessError("DOOR_NOT_CLOSED")
    # The item is still in there, which the device repeats a second later as ITEM_NOT_TAKEN.
    # Nothing is written, so the assignment stays awaiting_pickup and reopen_pickup can open the
    # same locker again without reissuing the code.
    if reported_item(session, locker, assignment) == "present":
        raise BusinessError("ITEM_STILL_INSIDE")
    # The API call itself is the explicit user confirmation. Reload under a row lock
    # after the sensor call so two completions cannot both end the assignment.
    item = session.scalar(select(FoundItem).where(FoundItem.id == found_item_id)
                          .with_for_update().execution_options(populate_existing=True))
    if item.status == "retrieved":
        session.rollback()
        return latest_assignment(session, found_item_id)
    session.refresh(assignment)
    if assignment.status != "awaiting_pickup":
        session.rollback()
        raise BusinessError("PICKUP_NOT_OPENED")
    item.status = "retrieved"
    assignment.status = "retrieved"
    # Ending the assignment releases the locker through the partial UNIQUE indexes.
    assignment.ended_at = assignment.ended_at or now()
    session.commit()
    return assignment


def search_stored_items(session: Session, *, category_id: UUID | None = None, kiosk_id: UUID | None = None,
                        limit: int = 20, offset: int = 0) -> list[dict]:
    """Internal exact-filter experiment; not a public search contract."""
    if not 1 <= limit <= 100 or offset < 0:
        raise ValueError("Invalid pagination")
    query = (select(FoundItem, Registration, Kiosk).join(Registration, FoundItem.registration_id == Registration.id)
             .join(StorageAssignment, StorageAssignment.found_item_id == FoundItem.id)
             .join(Locker, StorageAssignment.locker_id == Locker.id).join(Kiosk, Locker.kiosk_id == Kiosk.id)
             .where(FoundItem.status == "stored", StorageAssignment.status == "stored", StorageAssignment.ended_at.is_(None)))
    if category_id is not None:
        query = query.where(Registration.primary_category_id == category_id)
    if kiosk_id is not None:
        query = query.where(Kiosk.id == kiosk_id)
    rows = session.execute(query.order_by(FoundItem.created_at, FoundItem.id).limit(limit).offset(offset))
    return [{"item_id": item.id, "category_id": reg.primary_category_id, "kiosk_id": kiosk.id,
             "kiosk_name": kiosk.name, "location_description": kiosk.location_description,
             "latitude": kiosk.latitude, "longitude": kiosk.longitude} for item, reg, kiosk in rows]
