"""Registration, storage and ownership attempt persistence."""

from datetime import datetime, timezone
from uuid import UUID, uuid4

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, JSON, String, UniqueConstraint, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base


def now() -> datetime:
    return datetime.now(timezone.utc)


class Entity:
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class Kiosk(Entity, Base):
    __tablename__ = "kiosks"
    name: Mapped[str] = mapped_column(String(200))
    location_description: Mapped[str | None]
    latitude: Mapped[float | None]
    longitude: Mapped[float | None]
    __table_args__ = (
        CheckConstraint("(latitude IS NULL) = (longitude IS NULL)", name="coordinates_pair"),
        CheckConstraint("latitude BETWEEN -90 AND 90", name="latitude_range"),
        CheckConstraint("longitude BETWEEN -180 AND 180", name="longitude_range"),
    )


class Category(Entity, Base):
    __tablename__ = "categories"
    code: Mapped[str] = mapped_column(String(100), unique=True)
    name: Mapped[str] = mapped_column(String(200))


class Locker(Entity, Base):
    __tablename__ = "lockers"
    kiosk_id: Mapped[UUID] = mapped_column(ForeignKey("kiosks.id"))
    locker_number: Mapped[int]
    __table_args__ = (
        UniqueConstraint("kiosk_id", "locker_number"),
        CheckConstraint("locker_number > 0", name="positive_locker_number"),
    )


class Registration(Entity, Base):
    __tablename__ = "registrations"
    kiosk_id: Mapped[UUID] = mapped_column(ForeignKey("kiosks.id"))
    primary_category_id: Mapped[UUID | None] = mapped_column(ForeignKey("categories.id"))
    secondary_description: Mapped[str | None]
    found_location: Mapped[str | None] = mapped_column(String(200))
    status: Mapped[str] = mapped_column(default="draft")
    analysis_status: Mapped[str] = mapped_column(default="pending")
    analysis_input_image_ids: Mapped[list | None] = mapped_column(JSON().with_variant(JSONB, "postgresql"))
    analysis_features: Mapped[dict | None] = mapped_column(JSON().with_variant(JSONB, "postgresql"))
    # Stage, model attempt, start, deadline and failure code of the most recent analysis.
    analysis_progress: Mapped[dict | None] = mapped_column(JSON().with_variant(JSONB, "postgresql"))
    __table_args__ = (
        CheckConstraint("status IN ('draft','capturing','analyzing','ready','opening','awaiting_deposit','stored','blocked')", name="registration_status"),
        CheckConstraint("analysis_status IN ('pending','running','succeeded','failed')", name="analysis_status"),
    )


class FoundItem(Entity, Base):
    __tablename__ = "found_items"
    registration_id: Mapped[UUID] = mapped_column(ForeignKey("registrations.id"), unique=True)
    status: Mapped[str] = mapped_column(default="awaiting_deposit")
    __table_args__ = (
        CheckConstraint("status IN ('awaiting_deposit','stored','retrieved','missing')", name="item_status"),
    )


class OwnershipAttempt(Entity, Base):
    __tablename__ = "ownership_attempts"
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    version: Mapped[int]
    state: Mapped[dict] = mapped_column(JSON().with_variant(JSONB, "postgresql"))


class StorageAssignment(Entity, Base):
    __tablename__ = "storage_assignments"
    found_item_id: Mapped[UUID] = mapped_column(ForeignKey("found_items.id"))
    locker_id: Mapped[UUID] = mapped_column(ForeignKey("lockers.id"))
    status: Mapped[str] = mapped_column(default="reserved")
    deposited_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    __table_args__ = (
        CheckConstraint("status IN ('reserved','awaiting_deposit','stored','awaiting_pickup','retrieved','cancelled','missing')", name="assignment_status"),
        CheckConstraint("(status IN ('cancelled','retrieved','missing')) = (ended_at IS NOT NULL)", name="assignment_end"),
        Index("uq_active_locker", "locker_id", unique=True, postgresql_where=text("ended_at IS NULL"), sqlite_where=text("ended_at IS NULL")),
        Index("uq_active_item", "found_item_id", unique=True, postgresql_where=text("ended_at IS NULL"), sqlite_where=text("ended_at IS NULL")),
    )


class DeviceCommand(Base):
    __tablename__ = "device_commands"
    command_id: Mapped[str] = mapped_column(primary_key=True, default=lambda: str(uuid4()))
    registration_id: Mapped[UUID] = mapped_column(ForeignKey("registrations.id"))
    action: Mapped[str]
    shot_order: Mapped[int | None]
    storage_assignment_id: Mapped[UUID | None] = mapped_column(ForeignKey("storage_assignments.id"))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    status: Mapped[str] = mapped_column(default="sent")
    error_code: Mapped[str | None]
    __table_args__ = (
        Index("ix_device_commands_registration_shot", "registration_id", "shot_order"),
        CheckConstraint("status IN ('sent','succeeded','failed','unknown')", name="command_status"),
        CheckConstraint("(action = 'capture' AND shot_order IN (1,2) AND shot_order IS NOT NULL AND storage_assignment_id IS NULL) OR (action IN ('open','pickup_open') AND shot_order IS NULL AND storage_assignment_id IS NOT NULL)", name="command_target"),
    )


class ReturnCode(Entity, Base):
    """One-time pickup code. Only the hash is stored; the plaintext is returned once at issue time."""

    __tablename__ = "return_codes"
    found_item_id: Mapped[UUID] = mapped_column(ForeignKey("found_items.id"))
    code_hash: Mapped[str] = mapped_column(String(64), unique=True)
    status: Mapped[str] = mapped_column(default="active")
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    failed_attempts: Mapped[int] = mapped_column(default=0)
    __table_args__ = (
        CheckConstraint("status IN ('active','opening','used','locked','revoked')", name="return_code_status"),
        CheckConstraint("(status = 'used') = (used_at IS NOT NULL)", name="return_code_use"),
        CheckConstraint("failed_attempts >= 0", name="return_code_attempts"),
        # At most one usable code per item; reissuing revokes the previous one.
        Index("uq_open_return_code", "found_item_id", unique=True,
              postgresql_where=text("status IN ('active','opening')"), sqlite_where=text("status IN ('active','opening')")),
    )


class ItemImage(Entity, Base):
    __tablename__ = "item_images"
    registration_id: Mapped[UUID] = mapped_column(ForeignKey("registrations.id"))
    capture_command_id: Mapped[str] = mapped_column(ForeignKey("device_commands.command_id"), unique=True)
    shot_order: Mapped[int]
    object_key: Mapped[str] = mapped_column(unique=True)
    content_type: Mapped[str] = mapped_column(default="image/jpeg")
    byte_size: Mapped[int]
    received_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    __table_args__ = (
        UniqueConstraint("registration_id", "shot_order"),
        CheckConstraint("shot_order IN (1,2)", name="image_order"),
        CheckConstraint("byte_size > 0", name="image_size"),
        CheckConstraint("content_type = 'image/jpeg'", name="image_type"),
    )


class DeviceState(Base):
    """Latest device and locker state reported over MQTT.

    State topics are retained, so one row per target is enough: the broker replays the current
    value whenever the subscriber reconnects. `locker_number` 0 names the device itself, which is
    where a controller's online/offline and the capture box sensors are kept. There is no foreign
    key to `kiosks`: telemetry arrives from outside this service and an unknown kiosk id must be
    recorded or dropped, never raise inside the subscriber.
    """

    __tablename__ = "device_states"
    kiosk_id: Mapped[UUID] = mapped_column(primary_key=True)
    device: Mapped[str] = mapped_column(String(20), primary_key=True)
    locker_number: Mapped[int] = mapped_column(primary_key=True)
    connection: Mapped[str | None] = mapped_column(String(20))
    door: Mapped[str | None] = mapped_column(String(10))
    weight_g: Mapped[float | None]
    item: Mapped[str | None] = mapped_column(String(10))
    reported_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    __table_args__ = (
        CheckConstraint("device IN ('capture','locker')", name="device_state_device"),
        CheckConstraint("locker_number >= 0", name="device_state_target"),
        CheckConstraint("connection IS NULL OR connection IN ('online','offline')", name="device_state_connection"),
        CheckConstraint("door IS NULL OR door IN ('open','closed')", name="device_state_door"),
        CheckConstraint("item IS NULL OR item IN ('present','empty')", name="device_state_item"),
    )


class DeviceAlert(Entity, Base):
    """One received alert. Alerts are not retained by the broker, so each one is kept as a row.

    A persistent subscriber session can redeliver a queued QoS 1 alert after a restart, hence the
    unique key over the reported identity: a replay is dropped instead of counted twice.
    """

    __tablename__ = "device_alerts"
    kiosk_id: Mapped[UUID]
    code: Mapped[str] = mapped_column(String(40))
    severity: Mapped[str] = mapped_column(String(10))
    device: Mapped[str] = mapped_column(String(20))
    locker_number: Mapped[int | None]
    message: Mapped[str | None] = mapped_column(String(500))
    detail: Mapped[dict | None] = mapped_column(JSON().with_variant(JSONB, "postgresql"))
    reported_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    resolved_by: Mapped[str | None] = mapped_column(String(100))
    resolution_note: Mapped[str | None] = mapped_column(String(2000))
    __table_args__ = (
        CheckConstraint("severity IN ('alarm','warning')", name="device_alert_severity"),
        CheckConstraint("device IN ('capture','locker')", name="device_alert_device"),
        CheckConstraint("locker_number IS NULL OR locker_number > 0", name="device_alert_locker"),
        UniqueConstraint("kiosk_id", "code", "locker_number", "reported_at", name="uq_device_alert_report"),
        Index("ix_device_alerts_recent", "kiosk_id", "reported_at"),
        Index("ix_device_alerts_unresolved", "kiosk_id", "severity", "resolved_at"),
    )
