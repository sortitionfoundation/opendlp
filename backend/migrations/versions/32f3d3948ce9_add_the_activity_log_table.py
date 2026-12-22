"""add the activity log table

Revision ID: 32f3d3948ce9
Revises: f79de85a9c26
Create Date: 2026-12-22 16:05:18.046308

A new table only, so the previous release keeps working.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

import opendlp.adapters.orm

# revision identifiers, used by Alembic.
revision: str = "32f3d3948ce9"
down_revision: str | Sequence[str] | None = "f79de85a9c26"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        "activity_log_entries",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("seq", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("assembly_id", sa.UUID(), nullable=False),
        sa.Column("occurred_at", opendlp.adapters.orm.TZAwareDatetime(timezone=True), nullable=False),
        sa.Column("actor_kind", sa.String(length=20), nullable=False),
        sa.Column("actor_user_id", sa.UUID(), nullable=True),
        sa.Column("activity_type", sa.String(length=100), nullable=False),
        sa.Column("subject_id", sa.UUID(), nullable=True),
        sa.Column("details", postgresql.JSON(astext_type=sa.Text()), server_default=sa.text("'{}'"), nullable=False),
        sa.Column("comment_text", sa.Text(), server_default="", nullable=False),
        sa.Column("in_reply_to", sa.UUID(), nullable=True),
        sa.Column("personal_data", sa.Boolean(), server_default=sa.text("true"), nullable=False),
        sa.ForeignKeyConstraint(["actor_user_id"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["assembly_id"], ["assemblies.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["in_reply_to"], ["activity_log_entries.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_activity_log_actor_kind",
        "activity_log_entries",
        ["assembly_id", "actor_kind", sa.literal_column("occurred_at DESC")],
        unique=False,
    )
    op.create_index("ix_activity_log_subject", "activity_log_entries", ["subject_id"], unique=False)
    op.create_index(
        "ix_activity_log_timeline",
        "activity_log_entries",
        ["assembly_id", sa.literal_column("occurred_at DESC"), sa.literal_column("seq DESC")],
        unique=False,
    )
    op.create_index("ix_activity_log_type", "activity_log_entries", ["assembly_id", "activity_type"], unique=False)


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_index("ix_activity_log_type", table_name="activity_log_entries")
    op.drop_index("ix_activity_log_timeline", table_name="activity_log_entries")
    op.drop_index("ix_activity_log_subject", table_name="activity_log_entries")
    op.drop_index("ix_activity_log_actor_kind", table_name="activity_log_entries")
    op.drop_table("activity_log_entries")
