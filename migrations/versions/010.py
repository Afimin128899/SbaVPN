"""Upgrade targets and offline refund receipts."""

import sqlalchemy as sa
from alembic import op

revision = "010"
down_revision = "009"


def upgrade():
    op.add_column(
        "traffic_sales",
        sa.Column("target_plan", sa.String, nullable=False, server_default=""),
    )
    op.add_column(
        "traffic_sales",
        sa.Column("upgrade_tid", sa.Integer, sa.ForeignKey("tariffs.id")),
    )
    op.create_index("ix_traffic_sales_upgrade_tid", "traffic_sales", ["upgrade_tid"])
    op.create_table(
        "refund_receipts",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("created", sa.BigInteger, nullable=False),
        sa.Column(
            "oid", sa.Integer, sa.ForeignKey("orders.id"), nullable=False, unique=True
        ),
        sa.Column("reference", sa.String, nullable=False, unique=True),
    )
    op.create_index("ix_refund_receipts_oid", "refund_receipts", ["oid"])


def downgrade():
    op.drop_column("traffic_sales", "target_plan")
    op.drop_table("refund_receipts")
    op.drop_column("traffic_sales", "upgrade_tid")
