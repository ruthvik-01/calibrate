"""job search indexes (pg_trgm) and database-backed inventory state

Revision ID: a231030001
Revises: a231029001
Create Date: 2026-12-13
"""
from alembic import op
import sqlalchemy as sa

revision = "a231030001"
down_revision = "a231029001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # pg_trgm is present in production (Supabase) but not on every local
    # cluster; the index is an optimization, not a correctness requirement.
    op.execute(
        "DO $$ BEGIN CREATE EXTENSION IF NOT EXISTS pg_trgm; "
        "EXCEPTION WHEN feature_not_supported THEN RAISE NOTICE 'pg_trgm unavailable; skipping trigram index'; END $$"
    )
    trgm = op.get_bind().execute(
        sa.text("SELECT 1 FROM pg_extension WHERE extname = 'pg_trgm'")
    ).scalar()
    if trgm:
        op.create_index("ix_jobs_title_trgm", "jobs", ["title"],
                        postgresql_using="gin", postgresql_ops={"title": "gin_trgm_ops"})
    op.create_index("ix_jobs_company_lower", "jobs", [sa.text("lower(company)")])
    op.create_index("ix_jobs_location_lower", "jobs", [sa.text("lower(location)")])

    op.create_table(
        "inventory_state",
        sa.Column("id", sa.SmallInteger(), primary_key=True),
        sa.Column("version", sa.BigInteger(), nullable=False, server_default=sa.text("0")),
        sa.Column("fingerprint", sa.String(64), nullable=True),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.execute("INSERT INTO inventory_state (id, version) VALUES (1, 0)")


def downgrade() -> None:
    op.drop_table("inventory_state")
    op.drop_index("ix_jobs_location_lower", "jobs")
    op.drop_index("ix_jobs_company_lower", "jobs")
    if op.get_bind().execute(sa.text("SELECT 1 FROM pg_extension WHERE extname = 'pg_trgm'")).scalar():
        op.drop_index("ix_jobs_title_trgm", "jobs", postgresql_using="gin")
    op.execute("DROP EXTENSION IF EXISTS pg_trgm")