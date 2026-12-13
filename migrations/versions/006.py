"""Wallet funding orders have no VPN tariff."""
from alembic import op

revision = "006"
down_revision = "005"


def upgrade():
    op.alter_column("orders", "tid", nullable=True)


def downgrade():
    # PostgreSQL rejects this change if funding orders exist. Never erase payments.
    op.alter_column("orders", "tid", nullable=False)
