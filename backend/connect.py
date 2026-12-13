"""Private subscription URLs that preserve device binding on the upstream."""

import asyncio
import hmac
import re
from html import escape
from urllib.parse import urlsplit

import httpx
from fastapi import APIRouter, HTTPException, Request, Response
from fastapi.responses import HTMLResponse
from sqlalchemy import select

from backend.auth import D
from backend.core import digest, env, now, reveal
from backend.schema import subs, users

router = APIRouter()
CONNECT_PATH = re.compile(r"/api/connect/[1-9][0-9]{0,17}/[a-f0-9]{64}")
REQUEST_HEADERS = (
    "user-agent",
    "x-hwid",
    "x-device-os",
    "x-ver-os",
    "x-device-model",
    "x-bundle-id",
)
RESPONSE_HEADERS = (
    "profile-title",
    "profile-update-interval",
    "profile-web-page-url",
    "subscription-userinfo",
    "subscription-always-hwid-enable",
    "support-url",
    "x-hwid-max-devices-reached",
    "x-hwid-not-supported",
    "x-hwid-required",
    "x-hwid-error",
    "x-hwid-banned",
    "announce",
    "announce-url",
    "routing",
)
MAX_BODY = 2 * 1024 * 1024
PRIVATE = {
    "Cache-Control": "no-store",
    "X-Robots-Tag": "noindex, nofollow, noarchive",
    "Referrer-Policy": "no-referrer",
    "Content-Security-Policy": "default-src 'none'; frame-ancestors 'none'; base-uri 'none'",
    "X-Content-Type-Options": "nosniff",
}


def https_url(url):
    try:
        p = urlsplit(url)
        if (
            p.scheme == "https"
            and p.hostname
            and p.username is None
            and p.password is None
            and not any(c.isspace() or ord(c) < 32 or ord(c) == 127 for c in url)
            and "\\" not in url
        ):
            return p
    except ValueError:
        pass
    return None


def origin():
    if env("SUBSCRIPTION_CONNECT_PAGE", "") != "1":
        return ""
    configured = env("SUBSCRIPTION_PUBLIC_ORIGIN") or "https://" + env("DOMAIN", "")
    p = https_url(configured)
    if p and p.path in ("", "/") and not p.query and not p.fragment:
        return configured.rstrip("/")
    return ""


def allowed_upstream(url):
    p = https_url(url)
    hosts = {
        h.strip().lower() for h in env("SUBSCRIPTION_UPSTREAM_HOSTS", "").split(",")
    }
    try:
        return (
            p is not None
            and p.hostname in hosts
            and p.port in (None, 443)
            and not p.fragment
        )
    except ValueError:
        return False


def token_for(sid, url):
    return digest(f"sba:connect:v1:{sid}:{url}")


def connect_url(sid, encrypted_link):
    public = origin()
    if not public or not encrypted_link:
        return ""
    url = reveal(encrypted_link)
    if not allowed_upstream(url):
        return ""
    return f"{public}/api/connect/{sid}/{token_for(sid, url)}"


async def forward(url, headers):
    try:
        async with (
            asyncio.timeout(12),
            httpx.AsyncClient(
                follow_redirects=False, trust_env=False, timeout=8
            ) as client,
            client.stream(
                "GET", url, headers={**headers, "accept-encoding": "identity"}
            ) as upstream,
        ):
            if not (
                200 <= upstream.status_code < 300
                or upstream.status_code in (400, 401, 403, 404, 410, 429)
            ):
                raise HTTPException(502)
            # Do not let an upstream response execute as HTML or set browser cookies.
            body = bytearray()
            async for chunk in upstream.aiter_bytes(chunk_size=65536):
                if len(body) + len(chunk) > MAX_BODY:
                    raise HTTPException(502)
                body.extend(chunk)
            metadata = {
                name: upstream.headers[name]
                for name in RESPONSE_HEADERS
                if name in upstream.headers
            }
            return Response(
                bytes(body),
                status_code=upstream.status_code,
                headers={**PRIVATE, **metadata},
                media_type="text/plain",
            )
    except (httpx.HTTPError, TimeoutError):
        raise HTTPException(502) from None


@router.api_route("/api/connect/{sid}/{token}", methods=["GET", "HEAD"])
async def connection(sid: int, token: str, req: Request, d=D):
    public = origin()
    if not public or not CONNECT_PATH.fullmatch(req.url.path):
        raise HTTPException(404)
    item = (
        await d.execute(
            select(subs.c.link)
            .join(users, users.c.id == subs.c.uid)
            .where(
                subs.c.id == sid,
                subs.c.status == "active",
                subs.c.end > now(),
                ~subs.c.transition,
                ~users.c.blocked,
            )
        )
    ).scalar_one_or_none()
    url = reveal(item)
    if not allowed_upstream(url) or not hmac.compare_digest(token_for(sid, url), token):
        raise HTTPException(404)
    if req.method == "HEAD":
        return Response(headers=PRIVATE)
    if not req.headers.get("x-hwid", "").strip():
        own = escape(f"{public}{req.url.path}", quote=True)
        return HTMLResponse(
            '<!doctype html><html lang="ru"><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width, initial-scale=1">'
            "<title>Подключение SbaVPN</title><main><h1>Подключение SbaVPN</h1>"
            "<p>Скопируйте личную ссылку и импортируйте её в VPN-клиент "
            "с поддержкой идентификатора устройства.</p>"
            f'<p><input aria-label="Личная ссылка подписки" value="{own}" readonly></p>'
            f'<p><a href="v2raytun://import/{own}">Открыть в v2RayTun</a></p>'
            "<p>Не пересылайте эту ссылку.</p></main></html>",
            headers=PRIVATE,
        )
    # The provider decides whether this device can enroll; never synthesize identity.
    headers = {
        name: req.headers[name] for name in REQUEST_HEADERS if name in req.headers
    }
    if any(len(value) > 1024 for value in headers.values()):
        raise HTTPException(400)
    return await forward(url, headers)
