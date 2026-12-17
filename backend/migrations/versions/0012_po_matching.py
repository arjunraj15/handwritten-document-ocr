"""POC 2: PO match results, exceptions, decisions and approvals

Revision ID: 0012
Revises: 0011
"""
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql
from alembic import op

revision = "0012"
down_revision = "0011"
branch_labels = None
depends_on = None

JSON = sa.JSON().with_variant(postgresql.JSONB(), "postgresql")
DOC = lambda: sa.Column("document_id", sa.Uuid, sa.ForeignKey("documents.id", ondelete="CASCADE"), nullable=False)  # noqa: E731


def upgrade() -> None:
    op.add_column("documents", sa.Column("quote_override", sa.String(30)))  # quote a reviewer chose for a PO
    op.create_table(
        "po_matches",
        sa.Column("document_id", sa.Uuid, sa.ForeignKey("documents.id", ondelete="CASCADE"), primary_key=True),
        sa.Column("batch_id", sa.Uuid, nullable=False),
        sa.Column("po_id", sa.String(40)),
        sa.Column("quote_id", sa.String(30)),
        sa.Column("terms", sa.String(40)),
        sa.Column("blocked", sa.Boolean, nullable=False),
        sa.Column("duplicate_of", sa.Uuid),
        sa.Column("lines", JSON, nullable=False),
        sa.Column("matched_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_po_matches_po_id", "po_matches", ["po_id"])
    op.create_table(
        "po_exceptions",
        sa.Column("id", sa.Uuid, primary_key=True), DOC(),
        sa.Column("batch_id", sa.Uuid, nullable=False),
        sa.Column("position", sa.Integer, nullable=False),
        sa.Column("code", sa.String(40), nullable=False),
        sa.Column("severity", sa.String(10), nullable=False),
        sa.Column("po_id", sa.String(40)),
        sa.Column("row", sa.Integer),
        sa.Column("so_line", sa.Integer),
        sa.Column("field", sa.String(40), nullable=False),
        sa.Column("po_value", sa.Text, nullable=False),
        sa.Column("so_value", sa.Text, nullable=False),
        sa.Column("message", sa.Text, nullable=False),
        sa.Column("suggested_value", sa.String(80)),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_po_exceptions_document", "po_exceptions", ["document_id"])
    op.create_table(
        "po_decisions",
        sa.Column("id", sa.Uuid, primary_key=True), DOC(),
        sa.Column("code", sa.String(40), nullable=False),
        sa.Column("row", sa.Integer),
        sa.Column("field", sa.String(40), nullable=False),
        sa.Column("action", sa.String(20), nullable=False),
        sa.Column("old_value", sa.Text, nullable=False),
        sa.Column("new_value", sa.Text),
        sa.Column("reviewer", sa.String(80), nullable=False),
        sa.Column("comment", sa.Text, nullable=False),
        sa.Column("batch_id", sa.Uuid),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_po_decisions_document", "po_decisions", ["document_id"])
    op.create_table(
        "po_approvals",
        sa.Column("id", sa.Uuid, primary_key=True), DOC(),
        sa.Column("reviewer", sa.String(80), nullable=False),
        sa.Column("comment", sa.Text, nullable=False),
        sa.Column("batch_id", sa.Uuid),
        sa.Column("approved_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_po_approvals_document", "po_approvals", ["document_id"])


def downgrade() -> None:
    op.drop_column("documents", "quote_override")
    for t in ("po_approvals", "po_decisions", "po_exceptions", "po_matches"):
        op.drop_table(t)
