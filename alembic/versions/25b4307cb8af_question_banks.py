"""Add scoped question banks."""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql as pg

revision = "25b4307cb8af"
down_revision = "e5f6a7b8c9d0"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "question_banks",
        sa.Column("id", pg.UUID(as_uuid=True), primary_key=True),
        sa.Column("org_id", pg.UUID(as_uuid=True), sa.ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False),
        sa.Column("role_title", sa.String(255), nullable=False),
        sa.Column("questions", pg.JSONB(), nullable=False),
        sa.Column("weights", pg.JSONB(), nullable=False),
    )
    op.create_index("ix_question_banks_org_id", "question_banks", ["org_id"])


def downgrade():
    op.drop_table("question_banks")
