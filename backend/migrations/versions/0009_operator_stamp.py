"""inspection stamp per operator (inspectors stamp the routing sheet instead of writing initials)

Revision ID: 0009
Revises: 0008
"""
import sqlalchemy as sa
from alembic import op

revision = "0009"
down_revision = "0008"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("jd_operators", sa.Column("inspection_stamp", sa.String(10)))


def downgrade() -> None:
    op.drop_column("jd_operators", "inspection_stamp")
