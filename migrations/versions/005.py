"""Separate new RUB earnings from legacy points and reserve manual payouts."""

import sqlalchemy as sa
from alembic import op

revision = "005"
down_revision = "004"


def upgrade():
    # Earlier records may contain mixed currencies and fixed points. None of
    # their existing amount is reinterpreted as money.
    op.add_column(
        "referral_rewards",
        sa.Column("rub_kopecks", sa.BigInteger, nullable=False, server_default="0"),
    )
    op.create_table(
        "referral_payouts",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("created", sa.BigInteger, nullable=False),
        sa.Column(
            "uid", sa.Integer, sa.ForeignKey("users.id"), nullable=False, index=True
        ),
        sa.Column(
            "ticket",
            sa.Integer,
            sa.ForeignKey("support_tickets.id"),
            nullable=False,
            unique=True,
        ),
        sa.Column("method", sa.String, nullable=False),
        sa.Column("amount", sa.BigInteger, nullable=False),
        sa.Column("status", sa.String, nullable=False),
        sa.Column("reviewer", sa.Integer, sa.ForeignKey("users.id"), index=True),
        sa.Column("reviewed", sa.BigInteger, nullable=False),
        sa.CheckConstraint("method IN ('sbp', 'crypto')"),
        sa.CheckConstraint("status IN ('pending', 'paid', 'rejected')"),
        sa.CheckConstraint("amount >= 50000"),
    )
    op.create_index(
        "one_open_payout",
        "referral_payouts",
        ["uid"],
        unique=True,
        postgresql_where=sa.text("status = 'pending'"),
        sqlite_where=sa.text("status = 'pending'"),
    )


def downgrade():
    db = op.get_bind()
    if db.scalar(sa.text("SELECT count(*) FROM referral_payouts")) or db.scalar(
        sa.text("SELECT count(*) FROM referral_rewards WHERE rub_kopecks <> 0")
    ):
        raise RuntimeError("Нельзя удалить историю реферальных выплат")
    op.drop_table("referral_payouts")
    op.drop_column("referral_rewards", "rub_kopecks")
