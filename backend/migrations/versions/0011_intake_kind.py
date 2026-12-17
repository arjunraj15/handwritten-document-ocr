"""intake runs get a kind (routing_sheet | purchase_order): each POC has its own watched folder and sync history

Revision ID: 0011
Revises: 0010
"""
import sqlalchemy as sa
from alembic import op

revision = "0011"
down_revision = "0010"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("intake_runs", sa.Column("kind", sa.String(30), nullable=False, server_default="routing_sheet"))


def downgrade() -> None:
    op.drop_column("intake_runs", "kind")
