"""add user_edited_fields to profiles

Revision ID: a231029001
Revises: a231028001
Create Date: 2026-12-13
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "a231029001"
down_revision = "a231028001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "profiles",
        sa.Column(
            "user_edited_fields",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=True,
        ),
    )


def downgrade() -> None:
    op.drop_column("profiles", "user_edited_fields")