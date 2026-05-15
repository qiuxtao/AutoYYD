"""add_coord_drift_meters

Revision ID: 9d7f6c0a4b21
Revises: 346d0f7aef3c
Create Date: 2026-05-06 02:10:00.000000

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = "9d7f6c0a4b21"
down_revision: Union[str, None] = "346d0f7aef3c"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "system_configs",
        sa.Column("run_coord_drift_meters", sa.Float(), nullable=True, server_default="3.0"),
    )


def downgrade() -> None:
    op.drop_column("system_configs", "run_coord_drift_meters")
