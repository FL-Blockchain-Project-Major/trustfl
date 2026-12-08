"""Persist coordinator authentication nonces across restarts.

Revision ID: 4f2a_authorization_nonces
Revises: 9d3_phase7_coordinator_lease
"""

import sqlalchemy as sa
from alembic import op

revision = "4f2a_authorization_nonces"
down_revision = "9d3_phase7_coordinator_lease"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "authorization_nonces",
        sa.Column("client_id", sa.String(length=64), nullable=False),
        sa.Column("nonce_hash", sa.String(length=64), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("client_id", "nonce_hash"),
    )
    op.create_index(
        "ix_authorization_nonces_expires_at",
        "authorization_nonces",
        ["expires_at"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_authorization_nonces_expires_at", table_name="authorization_nonces")
    op.drop_table("authorization_nonces")
