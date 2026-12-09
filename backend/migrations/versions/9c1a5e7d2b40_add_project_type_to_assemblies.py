"""add project_type to assemblies

Revision ID: 9c1a5e7d2b40
Revises: 217e189e79ea
Create Date: 2026-12-09 15:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "9c1a5e7d2b40"
down_revision: str | Sequence[str] | None = "217e189e79ea"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    # Every existing project becomes live: it may hold real personal data, and
    # live is the type with the stricter rules. The server default also keeps
    # the previous release's inserts working while it is still serving requests.
    op.add_column(
        "assemblies",
        sa.Column("project_type", sa.String(length=20), server_default=sa.text("'live'"), nullable=False),
    )
    op.create_index(op.f("ix_assemblies_project_type"), "assemblies", ["project_type"], unique=False)


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_index(op.f("ix_assemblies_project_type"), table_name="assemblies")
    op.drop_column("assemblies", "project_type")
