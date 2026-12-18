"""add the address check tables and respondent columns

Revision ID: 5684a1654418
Revises: c654b45ee8dc
Create Date: 2026-12-16 10:48:51.781360

Everything here is an addition, so the previous release keeps working: it
never reads the new tables or columns, and its inserts into respondents get
the server defaults.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

import opendlp.adapters.orm

# revision identifiers, used by Alembic.
revision: str = "5684a1654418"
down_revision: str | Sequence[str] | None = "c654b45ee8dc"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

FK_NAME = "respondents_address_check_matched_id_fkey"


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        "address_check_settings",
        sa.Column("address_check_settings_id", sa.UUID(), nullable=False),
        sa.Column("assembly_id", sa.UUID(), nullable=False),
        sa.Column("enabled", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("postcode_field_key", sa.String(length=255), nullable=False),
        sa.Column("address_line_field_keys", postgresql.JSON(astext_type=sa.Text()), nullable=False),
        sa.Column("created_at", opendlp.adapters.orm.TZAwareDatetime(timezone=True), nullable=False),
        sa.Column("updated_at", opendlp.adapters.orm.TZAwareDatetime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["assembly_id"], ["assemblies.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("address_check_settings_id"),
        sa.UniqueConstraint("assembly_id"),
    )
    op.create_table(
        "invited_addresses",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("assembly_id", sa.UUID(), nullable=False),
        sa.Column("postcode_key", sa.String(length=32), nullable=False),
        sa.Column("postcode", sa.String(length=32), nullable=False),
        sa.Column("lines", postgresql.JSON(astext_type=sa.Text()), nullable=False),
        sa.Column("created_at", opendlp.adapters.orm.TZAwareDatetime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["assembly_id"], ["assemblies.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_invited_addresses_assembly_postcode_key",
        "invited_addresses",
        ["assembly_id", "postcode_key"],
        unique=False,
    )
    op.add_column(
        "respondents",
        sa.Column("address_check_calc", sa.String(length=16), server_default="", nullable=False),
    )
    op.add_column(
        "respondents",
        sa.Column("address_check_reason", sa.String(length=32), server_default="", nullable=False),
    )
    op.add_column(
        "respondents",
        sa.Column("address_check_decision", sa.String(length=16), server_default="", nullable=False),
    )
    op.add_column("respondents", sa.Column("address_check_matched_id", sa.UUID(), nullable=True))
    op.create_index(
        op.f("ix_respondents_address_check_matched_id"), "respondents", ["address_check_matched_id"], unique=False
    )
    op.create_foreign_key(
        FK_NAME, "respondents", "invited_addresses", ["address_check_matched_id"], ["id"], ondelete="SET NULL"
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_constraint(FK_NAME, "respondents", type_="foreignkey")
    op.drop_index(op.f("ix_respondents_address_check_matched_id"), table_name="respondents")
    op.drop_column("respondents", "address_check_matched_id")
    op.drop_column("respondents", "address_check_decision")
    op.drop_column("respondents", "address_check_reason")
    op.drop_column("respondents", "address_check_calc")
    op.drop_index("ix_invited_addresses_assembly_postcode_key", table_name="invited_addresses")
    op.drop_table("invited_addresses")
    op.drop_table("address_check_settings")
