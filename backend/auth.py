import asyncio
import hmac
import json
import os
import re
import secrets
from urllib.parse import parse_qsl

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError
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
)
from backend.schema import admins, audit, roles, sessions, users
from backend.security import rate_hits, security_notice, support_scope, totp_step

router = APIRouter()


CHANNELS = frozenset(("mini", "site", "admin"))
SESSION_TOKEN = re.compile(r"[A-Za-z0-9_-]{54}")
LOGIN_CODE = re.compile(r"[A-Za-z0-9_-]{20}")


def initdata(raw):
    try:
        if not isinstance(raw, str) or not 1 <= len(raw) <= 8192:
            raise ValueError
        pairs = parse_qsl(raw, strict_parsing=True, errors="strict", max_num_fields=40)
        values = dict(pairs)
        given = values.pop("hash")
        stamp = values["auth_date"]
        if (
            len(values) + 1 != len(pairs)
            or not re.fullmatch(r"[0-9a-f]{64}", given)
            or not re.fullmatch(r"[0-9]{1,12}", stamp)
        ):
            raise ValueError
        key = hmac.digest(b"WebAppData", os.environ["BOT_TOKEN"].encode(), "sha256")
        text = "\n".join(f"{k}={v}" for k, v in sorted(values.items()))
        require(
            hmac.compare_digest(
                given, hmac.new(key, text.encode(), "sha256").hexdigest()
            )
            and -30 <= now() - int(stamp) <= 300,
            "Сеанс Telegram устарел",
            401,
        )
        who = json.loads(values["user"])
        if (
            not isinstance(who, dict)
            or type(who.get("id")) is not int
            or not 0 < who["id"] < 2**52
            or not isinstance(who.get("first_name"), str)
            or not 1 <= len(who["first_name"]) <= 128
            or not isinstance(who.get("username", ""), str)
            or len(who.get("username", "")) > 64
            or "\x00" in who["first_name"] + who.get("username", "")
        ):
            raise ValueError
        ref = values.get("start_param", "")
        return who, ref if re.fullmatch(r"[A-Za-z0-9_-]{1,512}", ref) else "", given
    except (KeyError, ValueError, TypeError):
        raise HTTPException(401, "Ошибка входа") from None


class Login(BaseModel):
    data: str = Field(max_length=8192)
    password: str = Field("", max_length=256)
    otp: str = Field("", max_length=6)
    model_config = {"extra": "forbid"}


async def code_for(uid):
    code = secrets.token_urlsafe(15)
    await cache.set("login:" + digest(code), uid, ex=120)
    return code


async def session(d, response, uid, channel):
    require(channel in CHANNELS)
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
    require(channel in CHANNELS)
    ip = req.headers.get("x-real-ip") or (req.client.host if req.client else "unknown")
    received = now()
    key = f"login:{digest(ip[:128])}:{received // 60}"
    require(await rate_hits(key, 70) <= 15, "Слишком много попыток", 429)
    async with db.begin() as d:
        if channel == "mini":
            who, ref, key = initdata(b.data)
            require(
                await cache.set("init:" + key, "1", nx=True, ex=340),
                "Откройте приложение заново",
                401,
            )
            from .campaigns import PAYLOAD

            campaign = ref if re.fullmatch(PAYLOAD, ref) else ""
            u = await register(
                d,
                int(who["id"]),
                who["first_name"],
                who.get("username"),
                "" if campaign else ref.removeprefix("ref_"),
                campaign=campaign,
            )
        else:
            code = b.data.strip()
            require(LOGIN_CODE.fullmatch(code), "Код недействителен", 401)
            uid = await cache.getdel("login:" + digest(code))
            require(uid, "Код недействителен", 401)
            u = await one(d, users, users.c.id == int(uid), ~users.c.blocked)
            require(u, "Вход недоступен", 403)
            if channel == "admin":
                a = await one(
                    d, admins, admins.c.uid == u.id, admins.c.enabled, lock=True
                )
                require(a, "Отказано", 403)
                role = await d.scalar(select(roles.c.role).where(roles.c.id == a.role_id))
                require(role in ("owner", "support"), "Отказано", 403)
                key = f"admin-login:{u.id}:{received // 300}"
                require(int(await cache.get(key) or 0) < 5, "Слишком много попыток", 429)
                step = None
                try:
                    if await asyncio.to_thread(PasswordHasher().verify, a.password, b.password):
                        # Validate the code for the server-received step, not a
                        # later step after password verification.
                        step = totp_step(a, b.otp, received)
                except (InvalidHashError, VerificationError):
                    pass
                if step is None:
                    if await rate_hits(key, 310) == 3:
                        await security_notice(d, u.id, "Несколько неудачных входов в админку")
                    else:
                        await add(d, audit, uid=u.id, action="admin_login_denied")
                    response.status_code = 403
                    return {"detail": "Отказано"}
                await edit(d, admins, a.id, last_step=step)
                await security_notice(d, u.id, "Вход в админку")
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
    require(channel in CHANNELS, "Войдите в аккаунт", 401)
    token = req.cookies.get("__Host-sba" + channel, "")
    require(SESSION_TOKEN.fullmatch(token), "Войдите в аккаунт", 401)
    q = (
        select(users, sessions.c.channel)
        .join(sessions)
        .where(
            sessions.c.channel == channel,
            sessions.c.digest == digest(token),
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
    if u.channel == "admin":
        await add(d, audit, uid=u.id, action="logout")
    res.delete_cookie(
        name, secure=True, httponly=True,
        samesite="none" if u.channel == "mini" else "lax",
    )
    return {}


async def administrator(req: Request, d=D, u=U):
    require(u.channel == "admin", "Отказано", 403)
    role = await d.scalar(
        select(roles.c.role).join(admins).where(admins.c.uid == u.id, admins.c.enabled)
    )
    require(
        role == "owner" or role == "support" and support_scope(req.method, req.url.path),
        "Отказано",
        403,
    )
    await add(d, audit, uid=u.id, action=req.method + " " + req.url.path[:150])
    return u


A = Depends(administrator)
