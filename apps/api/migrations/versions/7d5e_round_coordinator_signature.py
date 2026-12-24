"""Add coordinator_signature and coordinator_public_key to rounds

Revision ID: 7d5e_round_coordinator_signature
Revises: 6c4d_housekeeping_indexes
Create Date: 2026-12-25 01:40:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "7d5e_round_coordinator_signature"
down_revision: str | None = "6c4d_housekeeping_indexes"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("rounds", sa.Column("coordinator_signature", sa.Text(), nullable=True))
    op.add_column("rounds", sa.Column("coordinator_public_key", sa.Text(), nullable=True))


def downgrade() -> None:
    op.drop_column("rounds", "coordinator_public_key")
    op.drop_column("rounds", "coordinator_signature")
