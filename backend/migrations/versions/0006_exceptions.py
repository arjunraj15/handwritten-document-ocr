"""exceptions (Phase 4 rules engine) and per-document reconciliation state

Revision ID: 0006
Revises: 0005
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None

JSON = sa.JSON().with_variant(postgresql.JSONB(), "postgresql")


def upgrade() -> None:
    op.create_table(
        "exceptions",
        sa.Column("id", sa.Uuid, primary_key=True),
        sa.Column("document_id", sa.Uuid, sa.ForeignKey("documents.id", ondelete="CASCADE"), nullable=False),
        sa.Column("batch_id", sa.Uuid, nullable=False),
        sa.Column("position", sa.Integer, nullable=False),
        sa.Column("code", sa.String(40), nullable=False),
        sa.Column("severity", sa.String(10), nullable=False),
        sa.Column("job_no", sa.String(20)),
        sa.Column("row", sa.Integer),
        sa.Column("op_seq", sa.Integer),
        sa.Column("field", sa.String(40), nullable=False),
        sa.Column("sheet_value", sa.Text, nullable=False),
        sa.Column("job_data_value", sa.Text, nullable=False),
        sa.Column("message", sa.Text, nullable=False),
        sa.Column("suggested_value", sa.String(80)),
        sa.Column("cell_ids", JSON, nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_exceptions_document", "exceptions", ["document_id"])
    op.create_index("ix_exceptions_severity", "exceptions", ["severity"])
    with op.batch_alter_table("documents") as b:
        b.add_column(sa.Column("reconciled_batch_id", sa.Uuid))
        b.add_column(sa.Column("reconciled_at", sa.DateTime(timezone=True)))
        b.add_column(sa.Column("exception_count", sa.Integer))


def downgrade() -> None:
    with op.batch_alter_table("documents") as b:
        b.drop_column("exception_count")
        b.drop_column("reconciled_at")
        b.drop_column("reconciled_batch_id")
    op.drop_table("exceptions")
