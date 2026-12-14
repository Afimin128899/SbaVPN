"""Wallet-funded traffic packs."""

import sqlalchemy as sa
from alembic import op

revision = "009"
down_revision = "008"


def upgrade():
    op.add_column(
        "subscriptions",
        sa.Column("traffic_cap", sa.BigInteger, nullable=False, server_default="0"),
    )
    op.create_table(
        "traffic_sales",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("uid", sa.Integer, sa.ForeignKey("users.id"), nullable=False),
        sa.Column("sid", sa.Integer, sa.ForeignKey("subscriptions.id"), nullable=False),
        sa.Column("ref", sa.String, nullable=False, unique=True),
        sa.Column("remote", sa.String, nullable=False),
        sa.Column("sandbox", sa.Boolean, nullable=False),
        sa.Column("status", sa.String, nullable=False),
        *(
            sa.Column(k, sa.BigInteger, nullable=False)
            for k in ("created", "gb", "amount", "cost", "settled")
        ),
    )
    for k in ("uid", "sid"):
        op.create_index("ix_traffic_sales_" + k, "traffic_sales", [k])


def downgrade():
    op.drop_table("traffic_sales")
    op.drop_column("subscriptions", "traffic_cap")
