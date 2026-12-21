"""add search keys to invited addresses

Revision ID: f79de85a9c26
Revises: 5684a1654418
Create Date: 2026-12-21 13:36:59.265635

Both columns are additions with a server default, so the previous release's
inserts keep working. The indexes are built on a table that no release has
written to yet, so building them holds nothing up. A row stored before this
has no keys, and is not offered as a suggestion until its list is deleted and
uploaded again.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = "f79de85a9c26"
down_revision: str | Sequence[str] | None = "5684a1654418"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column(
        "invited_addresses",
        sa.Column("number_parts", postgresql.ARRAY(sa.String()), server_default="{}", nullable=False),
    )
    op.add_column(
        "invited_addresses",
        sa.Column("word_starts", postgresql.ARRAY(sa.String()), server_default="{}", nullable=False),
    )
    op.create_index(
        "ix_invited_addresses_number_parts", "invited_addresses", ["number_parts"], unique=False, postgresql_using="gin"
    )
    op.create_index(
        "ix_invited_addresses_word_starts", "invited_addresses", ["word_starts"], unique=False, postgresql_using="gin"
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_index("ix_invited_addresses_word_starts", table_name="invited_addresses", postgresql_using="gin")
    op.drop_index("ix_invited_addresses_number_parts", table_name="invited_addresses", postgresql_using="gin")
    op.drop_column("invited_addresses", "word_starts")
    op.drop_column("invited_addresses", "number_parts")
