"""add interview_schedules table for calendar scheduling and .ics invitations

Revision ID: d4e5f6a7b8c9
Revises: c3d4e5f6a7b8
Create Date: 2026-11-24 19:22:00.000000
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "d4e5f6a7b8c9"
down_revision: Union[str, None] = "c3d4e5f6a7b8"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "interview_schedules",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("org_id", sa.UUID(), nullable=True),
        sa.Column("session_id", sa.UUID(), nullable=False),
        sa.Column("invite_token", sa.String(length=128), nullable=False),
        sa.Column("ics_uid", sa.String(length=128), nullable=False),
        sa.Column("sequence", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("candidate_name", sa.String(length=255), nullable=False),
        sa.Column("candidate_email", sa.String(length=255), nullable=True),
        sa.Column("organizer_email", sa.String(length=255), nullable=True),
        sa.Column("role_title", sa.String(length=255), nullable=False),
        sa.Column("scheduled_start", sa.DateTime(timezone=True), nullable=False),
        sa.Column("scheduled_end", sa.DateTime(timezone=True), nullable=False),
        sa.Column("duration_minutes", sa.Integer(), nullable=False),
        sa.Column("timezone", sa.String(length=64), nullable=False),
        sa.Column("meeting_url", sa.String(length=512), nullable=False),
        sa.Column("reminder_15m_sent_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["org_id"], ["organizations.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["session_id"], ["interview_sessions.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        op.f("ix_interview_schedules_ics_uid"),
        "interview_schedules",
        ["ics_uid"],
        unique=True,
    )
    op.create_index(
        op.f("ix_interview_schedules_invite_token"),
        "interview_schedules",
        ["invite_token"],
        unique=True,
    )
    op.create_index(
        op.f("ix_interview_schedules_org_id"),
        "interview_schedules",
        ["org_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_interview_schedules_scheduled_start"),
        "interview_schedules",
        ["scheduled_start"],
        unique=False,
    )
    op.create_index(
        op.f("ix_interview_schedules_session_id"),
        "interview_schedules",
        ["session_id"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index(op.f("ix_interview_schedules_session_id"), table_name="interview_schedules")
    op.drop_index(
        op.f("ix_interview_schedules_scheduled_start"), table_name="interview_schedules"
    )
    op.drop_index(op.f("ix_interview_schedules_org_id"), table_name="interview_schedules")
    op.drop_index(op.f("ix_interview_schedules_invite_token"), table_name="interview_schedules")
    op.drop_index(op.f("ix_interview_schedules_ics_uid"), table_name="interview_schedules")
    op.drop_table("interview_schedules")
