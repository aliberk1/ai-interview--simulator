"""add review_comments, human_evaluations and shared_report_links tables (P-09)

Revision ID: f6a7b8c9d0e1
Revises: 25b4307cb8af
"""

from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql as pg

revision: str = "f6a7b8c9d0e1"
down_revision: Union[str, None] = "25b4307cb8af"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "review_comments",
        sa.Column("id", pg.UUID(as_uuid=True), nullable=False),
        sa.Column("org_id", pg.UUID(as_uuid=True), nullable=True),
        sa.Column("session_id", sa.String(length=64), nullable=False),
        sa.Column("turn_index", sa.Integer(), nullable=True),
        sa.Column("author_email", sa.String(length=255), nullable=False),
        sa.Column("author_name", sa.String(length=255), nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("mentions", pg.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["org_id"], ["organizations.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_review_comments_org_id", "review_comments", ["org_id"], unique=False)
    op.create_index("ix_review_comments_session_id", "review_comments", ["session_id"], unique=False)

    op.create_table(
        "human_evaluations",
        sa.Column("id", pg.UUID(as_uuid=True), nullable=False),
        sa.Column("org_id", pg.UUID(as_uuid=True), nullable=True),
        sa.Column("session_id", sa.String(length=64), nullable=False),
        sa.Column("reviewer_email", sa.String(length=255), nullable=False),
        sa.Column("reviewer_name", sa.String(length=255), nullable=False),
        sa.Column("human_score", sa.Integer(), nullable=False),
        sa.Column("decision_override", sa.String(length=64), nullable=False),
        sa.Column("rationale", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["org_id"], ["organizations.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_human_evaluations_org_id", "human_evaluations", ["org_id"], unique=False)
    op.create_index(
        "ix_human_evaluations_session_id", "human_evaluations", ["session_id"], unique=False
    )

    op.create_table(
        "shared_report_links",
        sa.Column("id", pg.UUID(as_uuid=True), nullable=False),
        sa.Column("org_id", pg.UUID(as_uuid=True), nullable=True),
        sa.Column("session_id", sa.String(length=64), nullable=False),
        sa.Column("token", sa.String(length=128), nullable=False),
        sa.Column("pin_hash", sa.String(length=255), nullable=True),
        sa.Column("allowed_sections", pg.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("created_by_email", sa.String(length=255), nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["org_id"], ["organizations.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_shared_report_links_org_id", "shared_report_links", ["org_id"], unique=False)
    op.create_index(
        "ix_shared_report_links_session_id", "shared_report_links", ["session_id"], unique=False
    )
    op.create_index("ix_shared_report_links_token", "shared_report_links", ["token"], unique=True)


def downgrade() -> None:
    op.drop_table("shared_report_links")
    op.drop_table("human_evaluations")
    op.drop_table("review_comments")
