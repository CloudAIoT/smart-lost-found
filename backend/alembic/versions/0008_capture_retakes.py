"""Allow multiple capture commands while keeping one current image per shot."""

from alembic import op
import sqlalchemy as sa

revision = "0008_capture_retakes"
down_revision = "0007_alert_resolution"
branch_labels = None
depends_on = None

UNIQUE_NAME = "uq_device_commands_registration_id_shot_order"
NAMING = {"uq": "uq_%(table_name)s_%(column_0_name)s_%(column_1_name)s"}


def upgrade():
    # PostgreSQL names the original unnamed UNIQUE; SQLite leaves it unnamed.
    constraints = sa.inspect(op.get_bind()).get_unique_constraints("device_commands")
    constraint = next(value for value in constraints
                      if value["column_names"] == ["registration_id", "shot_order"])
    with op.batch_alter_table("device_commands", naming_convention=NAMING) as batch:
        batch.drop_constraint(constraint["name"] or UNIQUE_NAME, type_="unique")
        batch.create_index("ix_device_commands_registration_shot", ["registration_id", "shot_order"])


def downgrade():
    # Retake history cannot satisfy the old UNIQUE. Refuse to discard command history.
    duplicate = op.get_bind().execute(sa.text(
        "SELECT 1 FROM device_commands WHERE shot_order IS NOT NULL "
        "GROUP BY registration_id, shot_order HAVING COUNT(*) > 1 LIMIT 1"
    )).first()
    if duplicate is not None:
        raise RuntimeError("Cannot downgrade capture retakes while repeated shot commands exist")
    with op.batch_alter_table("device_commands", naming_convention=NAMING) as batch:
        batch.drop_index("ix_device_commands_registration_shot")
        batch.create_unique_constraint(UNIQUE_NAME, ["registration_id", "shot_order"])
