"""Add merkle_root and merkle_leaves to rounds

Revision ID: 5b3c_round_merkle_commitments
Revises: 4f2a_authorization_nonces
Create Date: 2026-12-22 11:25:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "5b3c_round_merkle_commitments"
down_revision: str | None = "4f2a_authorization_nonces"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("rounds", sa.Column("merkle_root", sa.String(length=128), nullable=True))
    op.add_column("rounds", sa.Column("merkle_leaves", sa.Text(), nullable=True))


def downgrade() -> None:
    op.drop_column("rounds", "merkle_leaves")
    op.drop_column("rounds", "merkle_root")
