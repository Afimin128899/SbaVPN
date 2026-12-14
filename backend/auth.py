import hmac
import json
import os
import secrets
from urllib.parse import parse_qsl

import pyotp
from argon2 import PasswordHasher
from argon2.exceptions import VerificationError
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import delete, select

from backend.core import (
    add,
    cache,
    db,
    digest,
    edit,
    now,
    one,
    register,
    require,
    reveal,
)
from backend.schema import admins, audit, roles, sessions, users

router = APIRouter()


def initdata(raw):
    try:
        pairs = parse_qsl(raw, strict_parsing=True)
        values = dict(pairs)
        require(len(values) == len(pairs))
        given = values.pop("hash")
        key = hmac.digest(b"WebAppData", os.environ["BOT_TOKEN"].encode(), "sha256")
        text = "\n".join(f"{k}={v}" for k, v in sorted(values.items()))
        require(
            hmac.compare_digest(
                given, hmac.new(key, text.encode(), "sha256").hexdigest()
            )
            and -30 <= now() - int(values["auth_date"]) <= 300,
            "Сеанс Telegram устарел",
            401,
        )
        return json.loads(values["user"]), values.get("start_param", ""), given
    except (KeyError, ValueError, TypeError):
        raise HTTPException(401, "Ошибка входа")


class Login(BaseModel):
    data: str = Field(max_length=8192)
    password: str = Field("", max_length=256)
    otp: str = Field("", max_length=6)


async def code_for(uid):
    code = secrets.token_urlsafe(15)
    await cache.set("login:" + digest(code), uid, ex=120)
    return code


async def session(d, response, uid, channel):
    token = secrets.token_urlsafe(40)
    ttl = 1800 if channel == "admin" else 86400
    await add(
        d, sessions, uid=uid, digest=digest(token), channel=channel, expires=now() + ttl
    )
    response.set_cookie(
        "__Host-sba" + channel,
        token,
        secure=True,
        httponly=True,
        samesite="none" if channel == "mini" else "lax",
        max_age=ttl,
    )


@router.post("/login")
async def login(req: Request, response: Response, b: Login):
    channel = req.headers.get("x-sba")
    key = "login-limit:" + req.headers.get("x-real-ip", req.client.host)
    hits = await cache.incr(key)
    if hits == 1:
        await cache.expire(key, 60)
    require(hits <= 15, "Слишком много попыток", 429)
    require(channel in ("mini", "site", "admin"))
    async with db.begin() as d:
        if channel == "mini":
            who, ref, key = initdata(b.data)
            require(
                await cache.set("init:" + key, "1", nx=True, ex=340),
                "Откройте приложение заново",
                401,
            )
            u = await register(
                d,
                int(who["id"]),
                who["first_name"],
                who.get("username"),
                ref.removeprefix("ref_"),
            )
        else:
            uid = await cache.getdel("login:" + digest(b.data.strip()))
            require(uid, "Код недействителен", 401)
            u = await one(d, users, users.c.id == int(uid), ~users.c.blocked)
            require(u, "Вход недоступен", 403)
            if channel == "admin":
                a = await one(
                    d, admins, admins.c.uid == u.id, admins.c.enabled, lock=True
                )
                require(a, "Отказано", 403)
                try:
                    PasswordHasher().verify(a.password, b.password)
                except VerificationError:
                    raise HTTPException(403, "Отказано")
                require(
                    a.last_step < now() // 30
                    and pyotp.TOTP(reveal(a.otp)).verify(b.otp),
                    "Отказано",
                    403,
                )
                await edit(d, admins, a.id, last_step=now() // 30)
                await add(d, audit, uid=u.id, action="login")
        if channel != "admin":
            from .activity import visit

            await visit(d, u.id, channel)
        await session(d, response, u.id, channel)
    return {"ok": True}


async def connection():
    async with db.begin() as d:
        yield d


D = Depends(connection)


async def current(req: Request, d=D):
    channel = req.headers.get("x-sba", "")
    q = (
        select(users, sessions.c.channel)
        .join(sessions)
        .where(
            sessions.c.channel == channel,
            sessions.c.digest == digest(req.cookies.get("__Host-sba" + channel, "")),
            sessions.c.expires > now(),
            ~users.c.blocked,
        )
    )
    u = (await d.execute(q)).mappings().first()
    require(u, "Войдите в аккаунт", 401)
    return u


U = Depends(current)


@router.get("/sessions")
async def active_sessions(req: Request, d=D, u=U):
    token = digest(req.cookies["__Host-sba" + u.channel])
    q = (
        select(
            sessions.c.id,
            sessions.c.channel,
            sessions.c.created,
            sessions.c.expires,
            (sessions.c.digest == token).label("current"),
        )
        .where(sessions.c.uid == u.id, sessions.c.expires > now())
        .order_by(sessions.c.created.desc())
        .limit(50)
    )
    return [dict(row) for row in (await d.execute(q)).mappings()]


@router.post("/sessions/revoke")
async def revoke_sessions(req: Request, sid: int = 0, d=D, u=U):
    token = digest(req.cookies["__Host-sba" + u.channel])
    q = delete(sessions).where(sessions.c.uid == u.id, sessions.c.digest != token)
    if sid:
        q = q.where(sessions.c.id == sid)
    result = await d.execute(q)
    if result.rowcount:
        await add(
            d, audit, uid=u.id, action="sessions_revoked", target=str(sid or "others")
        )
    return {"revoked": result.rowcount}


@router.post("/logout")
async def logout(req: Request, res: Response, d=D, u=U):
    name = "__Host-sba" + u.channel
    await d.execute(
        delete(sessions).where(sessions.c.digest == digest(req.cookies[name]))
    )
    res.delete_cookie(name, secure=True)
    return {}


async def administrator(req: Request, d=D, u=U):
    require(u.channel == "admin", "Отказано", 403)
    role = await d.scalar(
        select(roles.c.role).join(admins).where(admins.c.uid == u.id, admins.c.enabled)
    )
    require(
        role == "owner"
        or role == "support"
        and req.url.path.split("/")[3]
        in ("tickets", "reply", "support_tickets", "messages"),
        "Отказано",
        403,
    )
    await add(d, audit, uid=u.id, action=req.method + " " + req.url.path[:150])
    return u


A = Depends(administrator)
