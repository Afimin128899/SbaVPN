import asyncio
from alembic import context
from backend.core import db
from backend.schema import md


def run(conn):
    context.configure(connection=conn, target_metadata=md)
    with context.begin_transaction():
        context.run_migrations()


async def main():
    async with db.begin() as conn:
        await conn.run_sync(run)
    await db.dispose()


asyncio.run(main())
