from alembic import op
import sqlalchemy as sa

revision = "003"
down_revision = "002"


def upgrade():
    for name in ["sbp_requests", "wallet_entries"]:
        cols = [
            sa.Column("id", sa.Integer, primary_key=True),
            sa.Column("created", sa.BigInteger, nullable=False),
            sa.Column(
                "uid", sa.Integer, sa.ForeignKey("users.id"), nullable=False, index=True
            ),
            sa.Column("amount", sa.BigInteger, nullable=False),
            sa.Column("ref", sa.String, nullable=False, unique=True),
        ]
        if name == "sbp_requests":
            cols.extend(
                [
                    sa.Column("status", sa.String, nullable=False, index=True),
                    sa.Column("comment", sa.String, nullable=False),
                    sa.Column(
                        "reviewer", sa.Integer, sa.ForeignKey("users.id"), index=True
                    ),
                    sa.Column("reviewed", sa.BigInteger, nullable=False),
                    sa.Column("bank_ref", sa.String, unique=True),
                    sa.CheckConstraint("amount > 0"),
                ]
            )
        else:
            cols.append(sa.CheckConstraint("amount <> 0"))
        op.create_table(name, *cols)
    op.execute("""UPDATE tariffs SET prices=(
       (prices::jsonb - 'card' - 'sbp') ||
       CASE WHEN prices::jsonb ? 'sbp' THEN jsonb_build_object('wallet',prices::jsonb->'sbp')
       ELSE '{}'::jsonb END)::json WHERE prices::jsonb ?| array['card','sbp']""")
    op.execute(
        "UPDATE payment_providers SET enabled=false WHERE name IN ('sbp','card')"
    )
    op.execute(
        "UPDATE orders SET status='review', url='' WHERE method IN ('sbp','card') AND status='pending'"
    )


def downgrade():
    op.drop_table("wallet_entries")
    op.drop_table("sbp_requests")
