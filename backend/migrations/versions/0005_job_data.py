"""job data CSV snapshots: one batch per import, read-only rows per table

Revision ID: 0005
Revises: 0004
"""
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql
from alembic import op

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None

JSON = sa.JSON().with_variant(postgresql.JSONB(), "postgresql")


def _batch_fk():
    return sa.Column("batch_id", sa.Uuid, sa.ForeignKey("job_data_batches.id", ondelete="CASCADE"), nullable=False)


def _id():
    return sa.Column("id", sa.Integer, primary_key=True, autoincrement=True)


def upgrade() -> None:
    op.create_table(
        "job_data_batches",
        sa.Column("id", sa.Uuid, primary_key=True),
        sa.Column("imported_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("files", JSON, nullable=False),
        sa.Column("counts", JSON, nullable=False),
        sa.Column("issues", JSON, nullable=False),
        sa.Column("note", sa.Text),
    )
    op.create_index("ix_job_data_batches_imported_at", "job_data_batches", ["imported_at"])
    op.create_table(
        "jd_jobs", _id(), _batch_fk(),
        sa.Column("job_no", sa.String(20), nullable=False),
        sa.Column("customer_id", sa.String(20)), sa.Column("part_no", sa.String(60)), sa.Column("rev", sa.String(10)),
        sa.Column("description", sa.Text), sa.Column("qty_ordered", sa.Integer), sa.Column("quote_no", sa.String(30)),
        sa.Column("date_opened", sa.Date), sa.Column("due_date", sa.Date), sa.Column("billing_type", sa.String(20)),
        sa.Column("status", sa.String(30)), sa.Column("salesperson", sa.String(60)),
    )
    op.create_table(
        "jd_operations", _id(), _batch_fk(),
        sa.Column("job_no", sa.String(20), nullable=False), sa.Column("op_seq", sa.Integer, nullable=False),
        sa.Column("op_description", sa.String(120)), sa.Column("work_center", sa.String(20)),
        sa.Column("est_hours", sa.Float),
    )
    op.create_table(
        "jd_time_scans", _id(), _batch_fk(),
        sa.Column("scan_id", sa.String(30), nullable=False), sa.Column("job_no", sa.String(20), nullable=False),
        sa.Column("op_seq", sa.Integer, nullable=False), sa.Column("scan_date", sa.Date),
        sa.Column("operator", sa.String(10)), sa.Column("hours", sa.Float), sa.Column("qty_good", sa.Integer),
        sa.Column("qty_scrap", sa.Integer), sa.Column("source", sa.String(60)),
    )
    op.create_table(
        "jd_operators", _id(), _batch_fk(),
        sa.Column("initials", sa.String(10), nullable=False), sa.Column("name", sa.String(80)),
        sa.Column("department", sa.String(60)),
    )
    op.create_table(
        "jd_customers", _id(), _batch_fk(),
        sa.Column("customer_id", sa.String(20), nullable=False), sa.Column("customer_name", sa.String(120)),
        sa.Column("priority_customer", sa.Boolean), sa.Column("billing_terms", sa.String(40)),
        sa.Column("salesperson", sa.String(60)),
    )
    op.create_table(
        "jd_rates", _id(), _batch_fk(),
        sa.Column("work_center", sa.String(20), nullable=False), sa.Column("description", sa.String(120)),
        sa.Column("rate_per_hour_usd", sa.Float), sa.Column("effective_from", sa.Date),
        sa.Column("approved_by", sa.String(120)),
    )
    for t in ("jd_jobs", "jd_operations", "jd_time_scans", "jd_operators", "jd_customers", "jd_rates"):
        op.create_index(f"ix_{t}_batch_id", t, ["batch_id"])
    for t in ("jd_jobs", "jd_operations", "jd_time_scans"):
        op.create_index(f"ix_{t}_batch_job", t, ["batch_id", "job_no"])


def downgrade() -> None:
    for t in ("jd_rates", "jd_customers", "jd_operators", "jd_time_scans", "jd_operations", "jd_jobs", "job_data_batches"):
        op.drop_table(t)
