"""watched-folder intake runs, and where each document came from

Revision ID: 0008
Revises: 0007
"""
import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None

JSON = sa.JSON().with_variant(postgresql.JSONB(), "postgresql")


def upgrade() -> None:
    op.create_table(
        "intake_runs",
        sa.Column("id", sa.Uuid, primary_key=True),
        sa.Column("folder", sa.String(500), nullable=False),
        sa.Column("triggered_by", sa.String(80), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True)),
        sa.Column("found", sa.Integer, nullable=False),
        sa.Column("new", sa.Integer, nullable=False),
        sa.Column("duplicates", sa.Integer, nullable=False),
        sa.Column("rejected", sa.Integer, nullable=False),
        sa.Column("results", JSON, nullable=False),
    )
    op.create_index("ix_intake_runs_started_at", "intake_runs", ["started_at"])
    with op.batch_alter_table("documents") as b:
        b.add_column(sa.Column("source", sa.String(20), nullable=False, server_default="upload"))


def downgrade() -> None:
    with op.batch_alter_table("documents") as b:
        b.drop_column("source")
    op.drop_table("intake_runs")
