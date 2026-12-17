"""phase8_alerts_and_investigation

Revision ID: 8b2f1c4d9e01
Revises: 2d6a54ac8d74
Create Date: 2026-12-17 19:50:00.000000
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

import storage.db

revision = "8b2f1c4d9e01"
down_revision = "2d6a54ac8d74"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "surveillance_alerts",
        sa.Column("event_id", sa.String(length=64), nullable=False, server_default=""),
    )
    op.add_column(
        "surveillance_alerts",
        sa.Column("symbol", sa.String(length=32), nullable=False, server_default=""),
    )
    op.add_column(
        "surveillance_alerts",
        sa.Column(
            "investigation_history_json",
            sa.Text(),
            nullable=False,
            server_default="[]",
        ),
    )

    op.create_table(
        "price_alerts",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("user_id", sa.String(length=36), nullable=False),
        sa.Column("symbol", sa.String(length=32), nullable=False),
        sa.Column("condition", sa.String(length=16), nullable=False),
        sa.Column("target_price", storage.db.ExactDecimal(precision=28, scale=8), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("triggered_price", storage.db.ExactDecimal(precision=28, scale=8), nullable=True),
        sa.Column("triggered_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_price_alert_user_status", "price_alerts", ["user_id", "status"])


def downgrade() -> None:
    op.drop_index("ix_price_alert_user_status", table_name="price_alerts")
    op.drop_table("price_alerts")
    op.drop_column("surveillance_alerts", "investigation_history_json")
    op.drop_column("surveillance_alerts", "symbol")
    op.drop_column("surveillance_alerts", "event_id")
