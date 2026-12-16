import base64
import hashlib
import hmac
import os
import secrets
import time

from cryptography.fernet import Fernet
from fastapi import HTTPException
from redis.asyncio import Redis
from sqlalchemy import func, insert, select, update
from sqlalchemy.ext.asyncio import create_async_engine

from backend.schema import jobs, notes, refs, settings, users

from .logging_safe import install

install()
env = os.getenv
secret = os.environ["APP_SECRET"]
if len(secret) < 32:
    raise RuntimeError("APP_SECRET слишком короткий")
box = Fernet(base64.urlsafe_b64encode(hashlib.sha256(secret.encode()).digest()))
db = create_async_engine(
    os.environ["DATABASE_URL"], pool_pre_ping=True, hide_parameters=True
)
cache = Redis.from_url(os.environ["REDIS_URL"], decode_responses=True, socket_timeout=4)


def now():
    return int(time.time())


def seal(v):
    return box.encrypt(v.encode()).decode()


def reveal(v):
    return box.decrypt(v.encode()).decode() if v else ""


def digest(v):
    return hmac.new(secret.encode(), v.encode(), "sha256").hexdigest()


def require(ok, msg="Недоступно", status=400):
    if not ok:
        raise HTTPException(status, msg)


async def one(d, t, *where, lock=False):
    q = select(t).where(*where)
    if lock:
        q = q.with_for_update()
    return (await d.execute(q)).mappings().first()


async def rows(d, q):
    return [dict(x) for x in (await d.execute(q)).mappings()]


async def add(d, t, **values):
    return await d.scalar(insert(t).values(created=now(), **values).returning(t.c.id))


async def edit(d, t, i, **values):
    await d.execute(update(t).where(t.c.id == i).values(**values))


async def count(d, t, *where):
    return await d.scalar(select(func.count()).select_from(t).where(*where))


async def setting(d, k):
    s = await one(d, settings, settings.c.key == k)
    return s.value if s else {}


async def enqueue(d, kind, target, key=None, due=0):
    from sqlalchemy.dialects.postgresql import insert as upsert

    await d.execute(
        upsert(jobs)
        .values(
            created=now(),
            kind=kind,
            target=target,
            key=key or f"{kind}:{target}",
            due=due or now(),
        )
        .on_conflict_do_nothing(index_elements=["key"])
    )


async def notify(d, uid, key, body):
    from sqlalchemy.dialects.postgresql import insert as upsert

    i = await d.scalar(
        upsert(notes)
        .values(created=now(), uid=uid, key=key, body=body)
        .on_conflict_do_nothing(index_elements=["key"])
        .returning(notes.c.id)
    )
    if i:
        await enqueue(d, "notify", i)


async def register(d, tg, name, username="", ref="", *, campaign=""):
    from sqlalchemy.dialects.postgresql import insert as upsert

    i = await d.scalar(
        upsert(users)
        .values(
            created=now(),
            tg=tg,
            name=name,
            username=username or "",
            invite=secrets.token_urlsafe(12),
        )
        .on_conflict_do_nothing(index_elements=["tg"])
        .returning(users.c.id)
    )
    if i:
        from .operations import emit

        await emit(d, i, f"registration:{i}", "Новая регистрация")
    if i and ref:
        parent = await one(d, users, users.c.invite == ref, ~users.c.blocked)
        if parent and parent.id != i:
            await add(d, refs, uid=i, parent=parent.id)
    if not i:
        await d.execute(
            update(users)
            .where(users.c.tg == tg)
            .values(name=name, username=username or "")
        )
    u = await one(d, users, users.c.tg == tg)
    require(not u.blocked, "Доступ ограничен", 403)
    if campaign:
        from .campaigns import record_start

        await record_start(d, u.id, campaign, new_user=i is not None)
    return u
