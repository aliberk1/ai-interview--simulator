"""add org_email_settings, email_templates, and email_logs tables

Revision ID: c3d4e5f6a7b8
Revises: b2c3d4e5f6a7
Create Date: 2026-11-24 19:05:00.000000
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "c3d4e5f6a7b8"
down_revision: Union[str, None] = "b2c3d4e5f6a7"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "org_email_settings",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("org_id", sa.UUID(), nullable=True),
        sa.Column("provider", sa.String(length=32), nullable=False),
        sa.Column("from_email", sa.String(length=255), nullable=False),
        sa.Column("from_name", sa.String(length=255), nullable=False),
        sa.Column("reply_to", sa.String(length=255), nullable=True),
        sa.Column("smtp_host", sa.String(length=255), nullable=True),
        sa.Column("smtp_port", sa.Integer(), nullable=False),
        sa.Column("smtp_username", sa.String(length=255), nullable=True),
        sa.Column("smtp_password", sa.String(length=255), nullable=True),
        sa.Column("smtp_use_tls", sa.Boolean(), nullable=False),
        sa.Column("api_key", sa.String(length=255), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["org_id"], ["organizations.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        op.f("ix_org_email_settings_org_id"),
        "org_email_settings",
        ["org_id"],
        unique=True,
    )

    op.create_table(
        "email_templates",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("org_id", sa.UUID(), nullable=True),
        sa.Column("template_key", sa.String(length=64), nullable=False),
        sa.Column("name", sa.String(length=255), nullable=False),
        sa.Column("subject", sa.String(length=255), nullable=False),
        sa.Column("html_body", sa.Text(), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["org_id"], ["organizations.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("org_id", "template_key", name="uq_email_templates_org_key"),
    )
    op.create_index(
        op.f("ix_email_templates_org_id"),
        "email_templates",
        ["org_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_email_templates_template_key"),
        "email_templates",
        ["template_key"],
        unique=False,
    )

    op.create_table(
        "email_logs",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("org_id", sa.UUID(), nullable=True),
        sa.Column("session_id", sa.UUID(), nullable=True),
        sa.Column("invite_token", sa.String(length=128), nullable=True),
        sa.Column("template_key", sa.String(length=64), nullable=False),
        sa.Column("recipient_email", sa.String(length=255), nullable=False),
        sa.Column("recipient_name", sa.String(length=255), nullable=True),
        sa.Column("from_email", sa.String(length=255), nullable=False),
        sa.Column("subject", sa.String(length=255), nullable=False),
        sa.Column("rendered_html", sa.Text(), nullable=False),
        sa.Column("provider", sa.String(length=32), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("tracking_id", sa.String(length=64), nullable=False),
        sa.Column("opened_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("sent_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["org_id"], ["organizations.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["session_id"], ["interview_sessions.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        op.f("ix_email_logs_invite_token"),
        "email_logs",
        ["invite_token"],
        unique=False,
    )
    op.create_index(op.f("ix_email_logs_org_id"), "email_logs", ["org_id"], unique=False)
    op.create_index(
        op.f("ix_email_logs_recipient_email"),
        "email_logs",
        ["recipient_email"],
        unique=False,
    )
    op.create_index(
        op.f("ix_email_logs_session_id"),
        "email_logs",
        ["session_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_email_logs_template_key"),
        "email_logs",
        ["template_key"],
        unique=False,
    )
    op.create_index(
        op.f("ix_email_logs_tracking_id"),
        "email_logs",
        ["tracking_id"],
        unique=True,
    )


def downgrade() -> None:
    op.drop_index(op.f("ix_email_logs_tracking_id"), table_name="email_logs")
    op.drop_index(op.f("ix_email_logs_template_key"), table_name="email_logs")
    op.drop_index(op.f("ix_email_logs_session_id"), table_name="email_logs")
    op.drop_index(op.f("ix_email_logs_recipient_email"), table_name="email_logs")
    op.drop_index(op.f("ix_email_logs_org_id"), table_name="email_logs")
    op.drop_index(op.f("ix_email_logs_invite_token"), table_name="email_logs")
    op.drop_table("email_logs")

    op.drop_index(op.f("ix_email_templates_template_key"), table_name="email_templates")
    op.drop_index(op.f("ix_email_templates_org_id"), table_name="email_templates")
    op.drop_table("email_templates")

    op.drop_index(op.f("ix_org_email_settings_org_id"), table_name="org_email_settings")
    op.drop_table("org_email_settings")
