"""add job_postings and candidate_applications tables

Revision ID: b2c3d4e5f6a7
Revises: a1b2c3d4e5f6
Create Date: 2026-11-24 18:52:00.000000
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "b2c3d4e5f6a7"
down_revision: Union[str, None] = "a1b2c3d4e5f6"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "job_postings",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("org_id", sa.UUID(), nullable=True),
        sa.Column("created_by_user_id", sa.UUID(), nullable=True),
        sa.Column("title", sa.String(length=255), nullable=False),
        sa.Column("department", sa.String(length=128), nullable=True),
        sa.Column("location", sa.String(length=128), nullable=True),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("interview_preset", sa.String(length=64), nullable=False),
        sa.Column("interviewer_persona", sa.String(length=64), nullable=False),
        sa.Column("language", sa.String(length=16), nullable=False),
        sa.Column("duration_minutes", sa.Integer(), nullable=False),
        sa.Column("coding_enabled", sa.Boolean(), nullable=False),
        sa.Column("passing_score", sa.Integer(), nullable=False),
        sa.Column(
            "mandatory_questions",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=True,
        ),
        sa.Column(
            "required_skills",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=True,
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["created_by_user_id"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["org_id"], ["organizations.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        op.f("ix_job_postings_created_by_user_id"),
        "job_postings",
        ["created_by_user_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_job_postings_org_id"),
        "job_postings",
        ["org_id"],
        unique=False,
    )

    op.create_table(
        "candidate_applications",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("job_id", sa.UUID(), nullable=False),
        sa.Column("org_id", sa.UUID(), nullable=True),
        sa.Column("session_id", sa.UUID(), nullable=True),
        sa.Column("full_name", sa.String(length=255), nullable=False),
        sa.Column("email", sa.String(length=255), nullable=False),
        sa.Column("phone", sa.String(length=64), nullable=True),
        sa.Column("source", sa.String(length=32), nullable=False),
        sa.Column("stage", sa.String(length=32), nullable=False),
        sa.Column(
            "detected_skills",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=True,
        ),
        sa.Column("cv_match_score", sa.Integer(), nullable=True),
        sa.Column("cv_filename", sa.String(length=255), nullable=True),
        sa.Column("cv_summary", sa.Text(), nullable=True),
        sa.Column("notes", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["job_id"], ["job_postings.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["org_id"], ["organizations.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["session_id"], ["interview_sessions.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("job_id", "email", name="uq_candidate_applications_job_email"),
    )
    op.create_index(
        op.f("ix_candidate_applications_email"),
        "candidate_applications",
        ["email"],
        unique=False,
    )
    op.create_index(
        op.f("ix_candidate_applications_job_id"),
        "candidate_applications",
        ["job_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_candidate_applications_org_id"),
        "candidate_applications",
        ["org_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_candidate_applications_session_id"),
        "candidate_applications",
        ["session_id"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index(op.f("ix_candidate_applications_session_id"), table_name="candidate_applications")
    op.drop_index(op.f("ix_candidate_applications_org_id"), table_name="candidate_applications")
    op.drop_index(op.f("ix_candidate_applications_job_id"), table_name="candidate_applications")
    op.drop_index(op.f("ix_candidate_applications_email"), table_name="candidate_applications")
    op.drop_table("candidate_applications")

    op.drop_index(op.f("ix_job_postings_org_id"), table_name="job_postings")
    op.drop_index(op.f("ix_job_postings_created_by_user_id"), table_name="job_postings")
    op.drop_table("job_postings")
