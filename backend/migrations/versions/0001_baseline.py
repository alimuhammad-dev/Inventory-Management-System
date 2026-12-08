"""baseline

Revision ID: 0001
Revises:
Create Date: 2026-12-03

Empty baseline establishing the single linear migration chain.
All schema objects, RLS policies, SECURITY DEFINER functions, grants and
default privileges are managed exclusively through this chain.
"""
from collections.abc import Sequence

revision: str = "0001"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    pass


def downgrade() -> None:
    pass