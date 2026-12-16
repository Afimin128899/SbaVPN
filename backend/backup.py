"""One-time owner exports. The server has only the public age recipient."""

import asyncio
import hashlib
import os
import re
import subprocess
import tempfile
from pathlib import Path
from uuid import uuid4

from aiogram.types import BufferedInputFile
from sqlalchemy import select

from backend.core import add, cache, db, digest, edit, env, now, one, require
from backend.schema import admins, audit, jobs, roles, users
from backend.security import totp_step

KIND = "database_export"
CHUNK = 40 * 1024 * 1024


def recipient():
    key = env("BACKUP_AGE_RECIPIENT", "")
    return (
        key if re.fullmatch(r"age1[023456789acdefghjklmnpqrstuvwxyz]{58}", key) else ""
    )


def allowed(tg):
    return (
        tg > 0
        and str(tg) == env("BACKUP_OWNER_ID")
        and str(tg) in env("ADMIN_IDS", "").split(",")
        and bool(recipient())
    )


async def owner(d, uid, lock=False):
    u = await one(d, users, users.c.id == uid, ~users.c.blocked)
    require(u and allowed(u.tg), "Выгрузка не настроена для этого аккаунта", 403)
    a = await one(d, admins, admins.c.uid == uid, admins.c.enabled, lock=lock)
    require(
        a and await one(d, roles, roles.c.id == a.role_id, roles.c.role == "owner"),
        "Нет доступа",
        403,
    )
    return u, a


async def request_export(d, uid, otp):
    u, a = await owner(d, uid, True)
    key = f"export-limit:{uid}"
    hits = await cache.incr(key)
    if hits == 1:
        await cache.expire(key, 300)
    require(hits <= 5, "Повторите через 5 минут", 429)
    stamp = now()
    require(stamp // 30 > a.last_step, "Дождитесь следующего кода TOTP", 409)
    step = totp_step(a, otp, stamp)
    require(step is not None, "Неверный код", 403)
    require(
        not await one(d, jobs, jobs.c.kind == KIND, jobs.c.created > now() - 300),
        "Запрос уже принят. Интервал между выгрузками — 5 минут.",
        429,
    )
    await edit(d, admins, a.id, last_step=step)
    ticket = "export:" + uuid4().hex
    # The one-use authorization is deliberately absent from PostgreSQL dumps.
    await cache.set(ticket, digest(f"{uid}:{u.tg}:{recipient()}"), ex=600)
    i = await add(d, jobs, kind=KIND, key=ticket, target=uid, due=now())
    await add(d, audit, uid=uid, action="backup_requested", target=str(i))
    return {"id": i}


def encrypted_dump(path: Path, key: str):
    url = db.url
    config = {
        "PATH": os.environ["PATH"],
        "PGHOST": url.host,
        "PGPORT": str(url.port or 5432),
        "PGUSER": url.username,
        "PGPASSWORD": url.password or "",
        "PGDATABASE": url.database,
        "PGCONNECT_TIMEOUT": "10",
    }
    with (
        path.open("xb") as out,
        subprocess.Popen(
            ["pg_dump", "-Fc", "--no-password"],
            env=config,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
        ) as pg,
    ):
        try:
            subprocess.run(
                ["age", "-r", key],
                env={"PATH": config["PATH"]},
                stdin=pg.stdout,
                stdout=out,
                stderr=subprocess.DEVNULL,
                timeout=900,
                check=True,
            )
            if pg.wait(timeout=10) != 0:
                raise RuntimeError("dump failed")
        finally:
            if pg.poll() is None:
                pg.kill()
    if not path.stat().st_size:
        raise RuntimeError("empty dump")


async def deliver(bot, path, tg):
    total = (path.stat().st_size + CHUNK - 1) // CHUNK
    with path.open("rb") as stream:
        for i in range(1, total + 1):
            data = stream.read(CHUNK)
            name = path.name if total == 1 else f"{path.name}.{i:06}"
            await bot.send_document(
                chat_id=tg,
                document=BufferedInputFile(data, filename=name),
                caption=f"SbaVPN · PostgreSQL · age · {i}/{total}\nSHA-256 {hashlib.sha256(data).hexdigest()}",
                request_timeout=180,
            )
            if i < total:
                await asyncio.sleep(1.1)


async def export_once(bot):
    async with db.begin() as d:
        q = (
            select(jobs)
            .where(jobs.c.kind == KIND, ~jobs.c.done)
            .order_by(jobs.c.id)
            .limit(1)
            .with_for_update(skip_locked=True)
        )
        job = (await d.execute(q)).mappings().first()
        if not job:
            return
        # Commit before Telegram delivery. A restart cannot resend an ambiguous transfer.
        await edit(d, jobs, job.id, done=True, error="running", attempts=1)
    state = "sent"
    try:
        async with db.begin() as d:
            u, _ = await owner(d, job.target)
            key = recipient()
            require(await cache.getdel(job.key) == digest(f"{u.id}:{u.tg}:{key}"))
        with tempfile.TemporaryDirectory(prefix="sba-export-") as tmp:
            path = Path(tmp) / f"sbavpn-{job.created}-{job.id}.dump.age"
            await asyncio.to_thread(encrypted_dump, path, key)
            async with db.begin() as d:
                current, _ = await owner(d, u.id)
                require(current.tg == u.tg and key == recipient())
            await deliver(bot, path, u.tg)
    except Exception:
        state = "failed"
    async with db.begin() as d:
        await edit(d, jobs, job.id, error="" if state == "sent" else state)
        await add(
            d, audit, uid=job.target, action="backup_" + state, target=str(job.id)
        )


async def export_loop(bot):
    while True:
        await export_once(bot)
        await asyncio.sleep(3)
