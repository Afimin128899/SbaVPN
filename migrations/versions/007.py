"""Separate referral rewards for confirmed wallet credits."""

import sqlalchemy as sa
from alembic import op

revision = "007"
down_revision = "006"


def upgrade():
    op.add_column(
        "sbp_requests",
        sa.Column("method", sa.String, nullable=False, server_default="sbp"),
    )
    op.add_column(
        "sbp_requests",
        sa.Column("invoice", sa.String, nullable=False, server_default=""),
    )
    op.create_table(
        "fund_rewards",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("created", sa.BigInteger, nullable=False),
        sa.Column("uid", sa.Integer, sa.ForeignKey("users.id"), nullable=False),
        sa.Column(
            "source",
            sa.Integer,
            sa.ForeignKey("wallet_entries.id"),
            nullable=False,
            unique=True,
        ),
        *(
            sa.Column(k, sa.BigInteger, nullable=False)
            for k in ("commission", "first_bonus", "release")
        ),
    )
    for k in ("uid", "source"):
        op.create_index("ix_fund_rewards_" + k, "fund_rewards", [k])


def downgrade():
    op.drop_column("sbp_requests", "invoice")
    op.drop_column("sbp_requests", "method")
    op.drop_table("fund_rewards")
