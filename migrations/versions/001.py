from alembic import op
from migrations.initial import md

revision = "001"
down_revision = None


def upgrade():
    md.create_all(op.get_bind())


def downgrade():
    md.drop_all(op.get_bind())
