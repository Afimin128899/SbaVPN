"""Campaign links, first-touch registrations and actual daily ad spend."""

import sqlalchemy as sa
from alembic import op

revision = "012"
down_revision = "011"


def upgrade():
    op.create_table(
        "ad_campaigns",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("created", sa.BigInteger, nullable=False),
        sa.Column("code", sa.String, nullable=False, unique=True),
        sa.Column("name", sa.String, nullable=False),
        sa.Column("source", sa.String, nullable=False),
        sa.Column("enabled", sa.Boolean, nullable=False),
        sa.Column("budget_kopecks", sa.BigInteger),
        sa.CheckConstraint("budget_kopecks >= 0"),
    )
    op.create_table(
        "ad_campaign_starts",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("created", sa.BigInteger, nullable=False),
        sa.Column("cid", sa.Integer, sa.ForeignKey("ad_campaigns.id"), nullable=False),
        sa.Column("uid", sa.Integer, sa.ForeignKey("users.id"), nullable=False),
        sa.Column("attributed", sa.Boolean, nullable=False),
        sa.UniqueConstraint("cid", "uid"),
    )
    op.create_index("ix_ad_campaign_starts_cid", "ad_campaign_starts", ["cid"])
    op.create_index("ix_ad_campaign_starts_uid", "ad_campaign_starts", ["uid"])
    op.create_index("ix_ad_campaign_starts_created", "ad_campaign_starts", ["created"])
    op.create_index(
        "one_attributed_campaign",
        "ad_campaign_starts",
        ["uid"],
        unique=True,
        postgresql_where=sa.text("attributed"),
    )
    op.create_table(
        "ad_campaign_spend",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("created", sa.BigInteger, nullable=False),
        sa.Column("cid", sa.Integer, sa.ForeignKey("ad_campaigns.id"), nullable=False),
        sa.Column("day", sa.BigInteger, nullable=False),
        sa.Column("kopecks", sa.BigInteger, nullable=False),
        sa.CheckConstraint("kopecks >= 0"),
        sa.UniqueConstraint("cid", "day"),
    )
    op.create_index("ix_ad_campaign_spend_cid", "ad_campaign_spend", ["cid"])


def downgrade():
    op.drop_table("ad_campaign_spend")
    op.drop_table("ad_campaign_starts")
    op.drop_table("ad_campaigns")
