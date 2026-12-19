"""Notification categories and the order resulting from a confirmed top-up."""

import sqlalchemy as sa
from alembic import op

revision = "013"
down_revision = "012"


def upgrade():
    for field in ("traffic_alerts", "access_alerts"):
        op.add_column(
            "users",
            sa.Column(field, sa.Boolean, nullable=False, server_default=sa.true()),
        )
    # Keep existing opt-outs, including on an upgrade from a previous deployment.
    op.execute(
        "UPDATE users SET traffic_alerts=false, access_alerts=false WHERE NOT alerts"
    )
    op.add_column(
        "purchases_after_topup",
        sa.Column("oid", sa.Integer, sa.ForeignKey("orders.id"), nullable=True),
    )
    op.create_index("ix_purchases_after_topup_oid", "purchases_after_topup", ["oid"])


def downgrade():
    op.drop_index("ix_purchases_after_topup_oid", "purchases_after_topup")
    op.drop_column("purchases_after_topup", "oid")
    op.drop_column("users", "access_alerts")
    op.drop_column("users", "traffic_alerts")
