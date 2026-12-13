"""dedupe resumes and add unique (user_id, checksum) constraint

Revision ID: a231028001
Revises: a231027001
Create Date: 2026-12-13
"""
from alembic import op
import sqlalchemy as sa

revision = "a231028001"
down_revision = "a231027001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Re-point every reference at the earliest row per (user_id, checksum),
    # then delete the extras, so the unique constraint can be added.
    for table in ("skills", "experiences", "educations", "projects"):
        op.execute(
            f"""
            WITH dups AS (
                SELECT id,
                       row_number() OVER (
                           PARTITION BY user_id, checksum
                           ORDER BY created_at, id
                       ) AS rn
                FROM resumes
            )
            UPDATE {table} pe
            SET source_resume_id = (
                SELECT r2.id FROM resumes r2
                WHERE r2.user_id = pe.user_id AND r2.checksum = (
                    SELECT r3.checksum FROM resumes r3 WHERE r3.id = pe.source_resume_id
                )
                ORDER BY r2.created_at, r2.id LIMIT 1
            )
            FROM dups d
            WHERE d.rn > 1 AND pe.source_resume_id = d.id
            """
        )
    op.execute(
        """
        WITH dups AS (
            SELECT id,
                   row_number() OVER (
                       PARTITION BY user_id, checksum
                       ORDER BY created_at, id
                   ) AS rn
            FROM resumes
        )
        DELETE FROM resumes r
        USING dups d
        WHERE r.id = d.id AND d.rn > 1
        """
    )
    op.create_unique_constraint(
        "uq_resumes_user_checksum", "resumes", ["user_id", "checksum"]
    )


def downgrade() -> None:
    op.drop_constraint("uq_resumes_user_checksum", "resumes", type_="unique")