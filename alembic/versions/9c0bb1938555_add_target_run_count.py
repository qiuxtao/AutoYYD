"""add_target_run_count

Revision ID: 9c0bb1938555
Revises: 9d7f6c0a4b21
Create Date: 2026-06-28 00:22:49.321182

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '9c0bb1938555'
down_revision: Union[str, None] = '9d7f6c0a4b21'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "schedules",
        sa.Column("target_run_count", sa.Integer(), nullable=True, server_default="0"),
    )


def downgrade() -> None:
    op.drop_column("schedules", "target_run_count")
