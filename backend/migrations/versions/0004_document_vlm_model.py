"""documents.vlm_model: which local VLM reads the document (engine = vlm)

Revision ID: 0004
Revises: 0003
"""
import sqlalchemy as sa
from alembic import op

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("documents", sa.Column("vlm_model", sa.String(80)))


def downgrade() -> None:
    op.drop_column("documents", "vlm_model")
