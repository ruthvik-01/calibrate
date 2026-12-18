"""store employer form order on application fields

Revision ID: a231031002
Revises: a231031001
Create Date: 2026-12-18
"""
from alembic import op
import sqlalchemy as sa

revision = "a231031002"
down_revision = "a231031001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("application_fields", sa.Column("position", sa.Integer(), nullable=True))
    # Best-effort backfill: rows were inserted in form order, so physical order approximates it.
    op.execute(
        "UPDATE application_fields f SET position = r.rn FROM ("
        "SELECT id, row_number() OVER (PARTITION BY application_id ORDER BY ctid) - 1 AS rn "
        "FROM application_fields) r WHERE f.id = r.id"
    )


def downgrade() -> None:
    op.drop_column("application_fields", "position")
