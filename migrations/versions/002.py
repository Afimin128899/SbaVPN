from alembic import op

revision = "002"
down_revision = "001"
indexes = [
    ("job_lookup", "background_jobs", ["kind", "target", "created"]),
    ("provider_lookup", "orders", ["method", "provider_id"]),
    ("owner_history", "orders", ["uid", "created"]),
]


def upgrade():
    for name, table, cols in indexes:
        op.create_index(name, table, cols)


def downgrade():
    for name, table, _ in reversed(indexes):
        op.drop_index(name, table_name=table)
