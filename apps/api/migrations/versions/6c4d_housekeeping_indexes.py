"""Add database indexes for rounds and updates

Revision ID: 6c4d_housekeeping_indexes
Revises: 5b3c_round_merkle_commitments
Create Date: 2026-12-23 13:30:00.000000
"""

from collections.abc import Sequence

from alembic import op

revision: str = "6c4d_housekeeping_indexes"
down_revision: str | None = "5b3c_round_merkle_commitments"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_index("ix_rounds_status", "rounds", ["status"], unique=False)
    op.create_index("ix_updates_status", "updates", ["status"], unique=False)


def downgrade() -> None:
    op.drop_index("ix_updates_status", table_name="updates")
    op.drop_index("ix_rounds_status", table_name="rounds")
