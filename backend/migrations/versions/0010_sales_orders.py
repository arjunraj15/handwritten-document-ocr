"""POC 2: sales order CSV snapshots (one batch per import, read-only lines)

Revision ID: 0010
Revises: 0009
"""
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql
from alembic import op

revision = "0010"
down_revision = "0009"
branch_labels = None
depends_on = None

JSON = sa.JSON().with_variant(postgresql.JSONB(), "postgresql")


def upgrade() -> None:
    op.create_table(
        "sales_order_batches",
        sa.Column("id", sa.Uuid, primary_key=True),
        sa.Column("imported_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("files", JSON, nullable=False),
        sa.Column("counts", JSON, nullable=False),
        sa.Column("issues", JSON, nullable=False),
        sa.Column("note", sa.Text),
    )
    op.create_index("ix_sales_order_batches_imported_at", "sales_order_batches", ["imported_at"])
    op.create_table(
        "so_lines",
        sa.Column("id", sa.Integer, primary_key=True, autoincrement=True),
        sa.Column("batch_id", sa.Uuid, sa.ForeignKey("sales_order_batches.id", ondelete="CASCADE"), nullable=False),
        sa.Column("quote_id", sa.String(30), nullable=False),
        sa.Column("line_no", sa.Integer, nullable=False),
        sa.Column("part_no", sa.String(60), nullable=False),
        sa.Column("qty", sa.Integer, nullable=False),
        sa.Column("unit_price", sa.Float, nullable=False),
        sa.Column("requested_date", sa.Date),
        sa.Column("terms", sa.String(40)),
    )
    op.create_index("ix_so_lines_batch_id", "so_lines", ["batch_id"])
    op.create_index("ix_so_lines_batch_quote", "so_lines", ["batch_id", "quote_id"])


def downgrade() -> None:
    op.drop_table("so_lines")
    op.drop_table("sales_order_batches")
