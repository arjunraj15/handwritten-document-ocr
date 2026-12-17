"""review decisions (append-only audit), sheet approvals, reviewer's job number override

Revision ID: 0007
Revises: 0006
"""
import sqlalchemy as sa
from alembic import op

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "decisions",
        sa.Column("id", sa.Uuid, primary_key=True),
        sa.Column("document_id", sa.Uuid, sa.ForeignKey("documents.id", ondelete="CASCADE"), nullable=False),
        sa.Column("code", sa.String(40), nullable=False),
        sa.Column("row", sa.Integer),
        sa.Column("op_seq", sa.Integer),
        sa.Column("field", sa.String(40), nullable=False),
        sa.Column("action", sa.String(20), nullable=False),
        sa.Column("old_value", sa.Text, nullable=False),
        sa.Column("new_value", sa.Text),
        sa.Column("reviewer", sa.String(80), nullable=False),
        sa.Column("comment", sa.Text, nullable=False),
        sa.Column("batch_id", sa.Uuid),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_decisions_document", "decisions", ["document_id"])
    op.create_table(
        "sheet_approvals",
        sa.Column("id", sa.Uuid, primary_key=True),
        sa.Column("document_id", sa.Uuid, sa.ForeignKey("documents.id", ondelete="CASCADE"), nullable=False),
        sa.Column("reviewer", sa.String(80), nullable=False),
        sa.Column("comment", sa.Text, nullable=False),
        sa.Column("batch_id", sa.Uuid),
        sa.Column("approved_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_sheet_approvals_document", "sheet_approvals", ["document_id"])
    with op.batch_alter_table("documents") as b:
        b.add_column(sa.Column("job_no_override", sa.String(20)))


def downgrade() -> None:
    with op.batch_alter_table("documents") as b:
        b.drop_column("job_no_override")
    op.drop_table("sheet_approvals")
    op.drop_table("decisions")
