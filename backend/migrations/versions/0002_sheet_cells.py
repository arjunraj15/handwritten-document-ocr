"""sheet_cells and document form fields (POC 1 routing sheet extraction)

Revision ID: 0002
Revises: 0001
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None

JsonType = sa.JSON().with_variant(postgresql.JSONB(), "postgresql")


def upgrade() -> None:
    op.add_column("documents", sa.Column("document_type", sa.String(40)))
    op.add_column("documents", sa.Column("extraction", JsonType))

    op.create_table(
        "sheet_cells",
        sa.Column("id", sa.Uuid, primary_key=True),
        sa.Column("document_id", sa.Uuid, sa.ForeignKey("documents.id", ondelete="CASCADE"), nullable=False),
        sa.Column("position", sa.Integer, nullable=False),
        sa.Column("section", sa.String(20), nullable=False),
        sa.Column("field", sa.String(40), nullable=False),
        sa.Column("row", sa.Integer),
        sa.Column("text", sa.Text, nullable=False, server_default=""),
        sa.Column("confidence", sa.Float, nullable=False),
        sa.Column("needs_review", sa.Boolean, nullable=False, server_default=sa.false()),
        sa.Column("blank", sa.Boolean, nullable=False, server_default=sa.false()),
        sa.Column("flags", JsonType, nullable=False),
        sa.Column("polygon", JsonType, nullable=False),
        sa.Column("ink_polygon", JsonType),
        sa.Column("writer_id", sa.Integer),
        sa.Column("ocr_text", sa.Text, nullable=False, server_default=""),
        sa.Column("ocr_confidence", sa.Float),
        sa.Column("reread_text", sa.Text),
        sa.Column("reread_confidence", sa.Float),
        sa.Column("line_positions", JsonType, nullable=False),
        sa.Column("metrics", JsonType),
    )
    op.create_index("ix_sheet_cells_document_position", "sheet_cells", ["document_id", "position"])


def downgrade() -> None:
    op.drop_table("sheet_cells")
    op.drop_column("documents", "extraction")
    op.drop_column("documents", "document_type")
