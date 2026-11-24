"""add organizations, team members, org invites, email verification and password reset tokens

Revision ID: a1b2c3d4e5f6
Revises: 9f39d4048acf
Create Date: 2026-11-24 18:25:00.000000
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "a1b2c3d4e5f6"
down_revision: Union[str, None] = "9f39d4048acf"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "users",
        sa.Column(
            "is_email_verified",
            sa.Boolean(),
            nullable=False,
            server_default=sa.false(),
        ),
    )
    op.add_column(
        "users",
        sa.Column("email_verification_token", sa.String(length=128), nullable=True),
    )
    op.add_column(
        "users",
        sa.Column("email_verified_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index(
        op.f("ix_users_email_verification_token"),
        "users",
        ["email_verification_token"],
        unique=False,
    )

    op.create_table(
        "organizations",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("name", sa.String(length=255), nullable=False),
        sa.Column("slug", sa.String(length=128), nullable=False),
        sa.Column("plan", sa.String(length=32), nullable=False),
        sa.Column("created_by_user_id", sa.UUID(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["created_by_user_id"], ["users.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        op.f("ix_organizations_created_by_user_id"),
        "organizations",
        ["created_by_user_id"],
        unique=False,
    )
    op.create_index(op.f("ix_organizations_slug"), "organizations", ["slug"], unique=True)

    op.create_table(
        "organization_members",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("org_id", sa.UUID(), nullable=False),
        sa.Column("user_id", sa.UUID(), nullable=False),
        sa.Column("role", sa.String(length=32), nullable=False),
        sa.Column("invited_by_user_id", sa.UUID(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["invited_by_user_id"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["org_id"], ["organizations.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("org_id", "user_id", name="uq_organization_members_org_user"),
    )
    op.create_index(
        op.f("ix_organization_members_org_id"),
        "organization_members",
        ["org_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_organization_members_user_id"),
        "organization_members",
        ["user_id"],
        unique=False,
    )

    op.create_table(
        "organization_invites",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("org_id", sa.UUID(), nullable=False),
        sa.Column("email", sa.String(length=255), nullable=False),
        sa.Column("role", sa.String(length=32), nullable=False),
        sa.Column("token", sa.String(length=128), nullable=False),
        sa.Column("invited_by_user_id", sa.UUID(), nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("accepted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["invited_by_user_id"], ["users.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["org_id"], ["organizations.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        op.f("ix_organization_invites_email"),
        "organization_invites",
        ["email"],
        unique=False,
    )
    op.create_index(
        op.f("ix_organization_invites_org_id"),
        "organization_invites",
        ["org_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_organization_invites_token"),
        "organization_invites",
        ["token"],
        unique=True,
    )

    op.create_table(
        "password_reset_tokens",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("user_id", sa.UUID(), nullable=False),
        sa.Column("token_hash", sa.String(length=128), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("used_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        op.f("ix_password_reset_tokens_token_hash"),
        "password_reset_tokens",
        ["token_hash"],
        unique=True,
    )
    op.create_index(
        op.f("ix_password_reset_tokens_user_id"),
        "password_reset_tokens",
        ["user_id"],
        unique=False,
    )

    op.add_column("interview_sessions", sa.Column("org_id", sa.UUID(), nullable=True))
    op.create_index(
        op.f("ix_interview_sessions_org_id"),
        "interview_sessions",
        ["org_id"],
        unique=False,
    )
    op.create_foreign_key(
        "fk_interview_sessions_org_id_organizations",
        "interview_sessions",
        "organizations",
        ["org_id"],
        ["id"],
        ondelete="SET NULL",
    )

    op.add_column("document_chunks", sa.Column("org_id", sa.UUID(), nullable=True))
    op.create_index(
        op.f("ix_document_chunks_org_id"),
        "document_chunks",
        ["org_id"],
        unique=False,
    )
    op.create_foreign_key(
        "fk_document_chunks_org_id_organizations",
        "document_chunks",
        "organizations",
        ["org_id"],
        ["id"],
        ondelete="SET NULL",
    )

    op.add_column("interview_invites", sa.Column("org_id", sa.UUID(), nullable=True))
    op.create_index(
        op.f("ix_interview_invites_org_id"),
        "interview_invites",
        ["org_id"],
        unique=False,
    )
    op.create_foreign_key(
        "fk_interview_invites_org_id_organizations",
        "interview_invites",
        "organizations",
        ["org_id"],
        ["id"],
        ondelete="SET NULL",
    )


def downgrade() -> None:
    op.drop_constraint(
        "fk_interview_invites_org_id_organizations",
        "interview_invites",
        type_="foreignkey",
    )
    op.drop_index(op.f("ix_interview_invites_org_id"), table_name="interview_invites")
    op.drop_column("interview_invites", "org_id")

    op.drop_constraint(
        "fk_document_chunks_org_id_organizations",
        "document_chunks",
        type_="foreignkey",
    )
    op.drop_index(op.f("ix_document_chunks_org_id"), table_name="document_chunks")
    op.drop_column("document_chunks", "org_id")

    op.drop_constraint(
        "fk_interview_sessions_org_id_organizations",
        "interview_sessions",
        type_="foreignkey",
    )
    op.drop_index(op.f("ix_interview_sessions_org_id"), table_name="interview_sessions")
    op.drop_column("interview_sessions", "org_id")

    op.drop_index(op.f("ix_password_reset_tokens_user_id"), table_name="password_reset_tokens")
    op.drop_index(
        op.f("ix_password_reset_tokens_token_hash"), table_name="password_reset_tokens"
    )
    op.drop_table("password_reset_tokens")

    op.drop_index(op.f("ix_organization_invites_token"), table_name="organization_invites")
    op.drop_index(op.f("ix_organization_invites_org_id"), table_name="organization_invites")
    op.drop_index(op.f("ix_organization_invites_email"), table_name="organization_invites")
    op.drop_table("organization_invites")

    op.drop_index(op.f("ix_organization_members_user_id"), table_name="organization_members")
    op.drop_index(op.f("ix_organization_members_org_id"), table_name="organization_members")
    op.drop_table("organization_members")

    op.drop_index(op.f("ix_organizations_slug"), table_name="organizations")
    op.drop_index(op.f("ix_organizations_created_by_user_id"), table_name="organizations")
    op.drop_table("organizations")

    op.drop_index(op.f("ix_users_email_verification_token"), table_name="users")
    op.drop_column("users", "email_verified_at")
    op.drop_column("users", "email_verification_token")
    op.drop_column("users", "is_email_verified")
