"""Daily authenticated visits and correction of the old 100 RUB minimum."""

import sqlalchemy as sa
from alembic import op

revision = "008"
down_revision = "007"


def upgrade():
    op.create_table(
        "visits",
        sa.Column("id", sa.Integer, primary_key=True),
        sa.Column("created", sa.BigInteger, nullable=False),
        sa.Column("uid", sa.Integer, sa.ForeignKey("users.id"), nullable=False),
        sa.Column("channel", sa.String, nullable=False),
        sa.Column("day", sa.BigInteger, nullable=False),
        sa.Column("hits", sa.BigInteger, nullable=False),
        sa.UniqueConstraint("uid", "channel", "day"),
    )
    for col in ("uid", "created"):
        op.create_index("ix_visits_" + col, "visits", [col])
    op.execute("""UPDATE settings SET value = CAST(jsonb_set(CAST(value AS jsonb), '{minimum_rub}', '10') AS json)
        WHERE key='funding' AND value->>'minimum_rub'='100'""")


def downgrade():
    op.drop_table("visits")
    # Keep the current operator-selected minimum.
