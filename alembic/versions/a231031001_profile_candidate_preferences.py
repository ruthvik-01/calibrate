"""add candidate preference columns to profiles

Revision ID: a231031001
Revises: a231030001
Create Date: 2026-12-14
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "a231031001"
down_revision = "a231030001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "profiles",
        sa.Column(
            "preferred_locations",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=True,
        ),
    )
    op.add_column(
        "profiles",
        sa.Column(
            "preferred_skills",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=True,
        ),
    )
    op.add_column(
        "profiles",
        sa.Column(
            "remote_only",
            sa.Boolean(),
            nullable=False,
            server_default=sa.text("false"),
        ),
    )
    op.add_column(
        "profiles",
        sa.Column(
            "work_mode",
            sa.String(length=32),
            nullable=False,
            server_default=sa.text("'onsite'"),
        ),
    )


def downgrade() -> None:
    op.drop_column("profiles", "work_mode")
    op.drop_column("profiles", "remote_only")
    op.drop_column("profiles", "preferred_skills")
    op.drop_column("profiles", "preferred_locations")
