"""Remove WhatsApp-specific persistence from the task schema.

Revision ID: 20261216_0002
Revises: 20261214_0001
Create Date: 2026-12-16
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "20261216_0002"
down_revision: str | None = "20261214_0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.drop_table("inbound_messages")
    op.drop_constraint("uq_tasks_source_message_id", "tasks", type_="unique")
    op.drop_column("tasks", "source_message_id")


def downgrade() -> None:
    op.add_column("tasks", sa.Column("source_message_id", sa.String(length=255), nullable=True))
    op.create_unique_constraint("uq_tasks_source_message_id", "tasks", ["source_message_id"])
    op.create_table(
        "inbound_messages",
        sa.Column("message_id", sa.String(length=255), primary_key=True),
        sa.Column("received_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("processed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("processing_state", sa.String(length=32), nullable=False),
        sa.Column("last_error", sa.String(length=2000), nullable=True),
        sa.CheckConstraint(
            "processing_state IN ('received', 'processing', 'processed', 'failed')",
            name="ck_inbound_messages_state",
        ),
    )
