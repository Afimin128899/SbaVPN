"""Explicit recurring and single-use wallet authorizations."""

from alembic import op
import sqlalchemy as sa

revision = "011"
down_revision = "010"


def upgrade():
    op.add_column(
        "subscriptions",
        sa.Column("renew_terms", sa.JSON, nullable=False, server_default="{}"),
    )
    op.create_table(
        "purchases_after_topup",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("created", sa.BigInteger, nullable=False),
        sa.Column("uid", sa.Integer, sa.ForeignKey("users.id"), nullable=False),
        sa.Column("source", sa.String, nullable=False, unique=True),
        sa.Column("consent", sa.String, nullable=False, unique=True),
        sa.Column("terms", sa.JSON, nullable=False),
        sa.Column("status", sa.String, nullable=False),
    )
    op.create_index("ix_purchases_after_topup_uid", "purchases_after_topup", ["uid"])


def downgrade():
    op.drop_table("purchases_after_topup")
    op.drop_column("subscriptions", "renew_terms")
