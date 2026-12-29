"""add last targets import filename

Revision ID: e41abb422d3d
Revises: f79de85a9c26
Create Date: 2026-12-22 15:00:00.000000

An addition with a server default, so the previous release's inserts keep
working. Projects whose targets were imported before this have no name stored,
and show the count without one until their targets are imported again.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "e41abb422d3d"
down_revision: str | Sequence[str] | None = "f79de85a9c26"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column(
        "assembly_csv",
        sa.Column("last_targets_import_filename", sa.String(length=500), server_default="", nullable=False),
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_column("assembly_csv", "last_targets_import_filename")
