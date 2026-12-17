"""Private subscription URLs that preserve device binding on the upstream."""

import asyncio
import base64
import hmac
import io
import ipaddress
import re
import socket
from datetime import datetime, timedelta, timezone
from html import escape
from pathlib import Path
from secrets import token_urlsafe
from urllib.parse import urlsplit

import httpx
import qrcode
from fastapi import APIRouter, HTTPException, Request, Response
from sqlalchemy import select

from backend.auth import D
from backend.core import digest, env, now, reveal
from backend.schema import subs, tariffs, users

router = APIRouter()
CONNECT_PATH = re.compile(r"/api/connect/[1-9][0-9]{0,17}/[a-f0-9]{64}")
SHORT_PATH = re.compile(r"/sub/[1-9][0-9]{0,17}-[a-f0-9]{64}")
CLIENT = re.compile(
    r"\b(happ|incy|v2raytun|v2rayng|hiddify|sing-box|clash|mihomo|streisand|nekobox)\b",
    re.I,
)
HAPP_CLIENT = re.compile(r"\bhapp\b", re.I)
USERINFO_FIELD = re.compile(r"(upload|download|total|expire)\s*=\s*([0-9]{1,19})", re.I)
DEVICE_LIMIT_HEADERS = ("x-hwid-max-devices-reached", "x-hwid-limit")
REQUEST_HEADERS = (
    "accept",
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
    "sub-expire",
    "expiry-banner-text",
    "subscription-always-hwid-enable",
    "support-url",
    *DEVICE_LIMIT_HEADERS,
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
    if env("SUBSCRIPTION_PROVIDER_IMPORT") == "1":
        return f"{public}/sub/{sid}-{token_for(sid, url)}"
    return f"{public}/api/connect/{sid}/{token_for(sid, url)}"


_LANDING = (
    Path(__file__)
    .with_name("connect.html")
    .read_text()
    .replace(
        "__WAVE__", base64.b64encode(Path("assets/50_wave.png").read_bytes()).decode()
    )
    .replace(
        "__LOGO__", base64.b64encode(Path("assets/28_logo.png").read_bytes()).decode()
    )
)


def landing(link, item, *, provider_import=False):
    transition = getattr(item, "transition", False)
    until = (
        datetime.fromtimestamp(item.end, timezone(timedelta(hours=3))).strftime(
            "%d.%m.%Y · %H:%M МСК"
        )
        if item.days
        else "Бессрочно"
    )
    capacity = item.traffic_cap or item.traffic
    traffic = (
        f"<div><dt>Белые списки</dt><dd>{capacity / 2**30:g} ГБ</dd></div>"
        + f'<div><dt>Осталось</dt><dd>{max(0, capacity - getattr(item, "used", 0)) / 2**30:.2f} ГБ <progress max="{capacity}" value="{max(0, capacity - getattr(item, "used", 0))}"></progress></dd></div>'
        if capacity
        else ""
    )
    bot = (env("BOT_USERNAME") or "").lstrip("@")
    actions = []
    if re.fullmatch(r"[a-zA-Z0-9_]{3,32}", bot):

        def action(name, label):
            actions.append(
                f'<a href="https://t.me/{bot}?start={name}_{item.id}">{label}</a>'
            )

        if not transition and not item.trial:
            if item.days and item.enabled:
                action("renew", "Продлить подписку")
            if capacity:
                action("packs", "Докупить ГБ")
        elif item.trial and not transition:
            actions.append(
                f'<a href="https://t.me/{bot}?start=plans">Выбрать тариф</a>'
            )

    buf = io.BytesIO()
    qrcode.make(link, box_size=6, border=4).save(buf, format="PNG")
    qr = base64.b64encode(buf.getvalue()).decode()
    nonce = token_urlsafe()
    policy = (
        "default-src 'none'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'; "
        f"img-src data:; style-src 'nonce-{nonce}'; script-src 'nonce-{nonce}'"
    )
    return Response(
        _LANDING.replace("__NONCE__", nonce)
        .replace("__QR__", qr)
        .replace("__UNTIL__", until)
        .replace("__STATUS__", "Переход" if transition else "Активна")
        .replace(
            "__TRANSITION__",
            "<p>Если подписка уже добавлена, обновите её в VPN-приложении. "
            "Постоянная ссылка при переходе не меняется.</p>" if transition else "",
        )
        .replace(
            "__IMPORT_NOTE__",
            "<p>Этот способ добавляет прямую ссылку поставщика. "
            "В приложении будет сохранён его домен, а не адрес SbaVPN.</p>"
            if provider_import else "",
        )
        .replace("__ACTIONS__", "".join(actions))
        .replace("__TRAFFIC__", traffic)
        .replace("__DEVICES__", str(item.devices or item.plan_devices or "—"))
        .replace("__TITLE__", escape(item.name, quote=True))
        .replace("__LINK__", escape(link, quote=True)),
        media_type="text/html",
        headers={**PRIVATE, "Content-Security-Policy": policy},
    )


async def resolve_public(host):
    addresses = await asyncio.get_running_loop().getaddrinfo(
        host, 443, type=socket.SOCK_STREAM
    )
    ips = [ipaddress.ip_address(row[4][0]) for row in addresses]
    if not ips or any(
        not ip.is_global
        or ip.is_multicast
        or ip.is_reserved
        or (ip.version == 6 and (ip.ipv4_mapped or ip.sixtofour or ip.teredo))
        for ip in ips
    ):
        raise ValueError("Недопустимый IP")
    # Prefer IPv4 on Docker networks without IPv6 connectivity.
    return str(min(ips, key=lambda ip: ip.version))


async def forward(url, headers):
    try:
        async with asyncio.timeout(12):
            host = urlsplit(url).hostname
            ip = await resolve_public(host)
            return await download(httpx.URL(url).copy_with(host=ip), host, headers)
    except (OSError, ValueError, httpx.HTTPError, TimeoutError):
        raise HTTPException(502) from None


async def download(url, host, headers):
    try:
        async with (
            httpx.AsyncClient(
                follow_redirects=False, trust_env=False, timeout=8
            ) as client,
            client.stream(
                "GET",
                url,
                headers={**headers, "host": host, "accept-encoding": "identity"},
                extensions={"sni_hostname": host},
            ) as upstream,
        ):
            if not (
                200 <= upstream.status_code < 300
                or upstream.status_code in (400, 401, 403, 404, 410, 429)
            ):
                raise HTTPException(502)
            # Do not let an upstream response execute as HTML or set browser cookies.
            if (
                upstream.headers.get("content-encoding", "identity").lower()
                != "identity"
            ):
                raise HTTPException(502)
            body = bytearray()
            async for chunk in upstream.aiter_bytes(chunk_size=65536):
                if len(body) + len(chunk) > MAX_BODY:
                    raise HTTPException(502)
                body.extend(chunk)
            if upstream.is_success and (
                not body.strip()
                or "text/html" in upstream.headers.get("content-type", "").lower()
                or body.lstrip().lower().startswith((b"<!doctype html", b"<html"))
            ):
                raise HTTPException(502)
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


def supply_expiry(headers, end, agent):
    raw = headers.get("subscription-userinfo", "")
    if raw.strip() == "0":
        # INCY documents this value as an explicit opt-out of subscription info.
        return
    if any(
        headers.get(name, "").strip().lower() in ("true", "1")
        for name in DEVICE_LIMIT_HEADERS
    ):
        # A provider may communicate a limit even on a nominally successful response.
        return
    fields = {}
    for value in raw.split(";"):
        if (match := USERINFO_FIELD.fullmatch(value.strip())) and (
            int(match[2]) <= 2**63 - 1
        ):
            fields.setdefault(match[1].lower(), match[2])
    if not int(fields.get("expire", "0")):
        fields["expire"] = str(end)
        headers["subscription-userinfo"] = "; ".join(
            f"{name}={value}" for name, value in fields.items()
        )
    # Happ's native notice uses the saved expiry. Respect an explicit upstream setting.
    if HAPP_CLIENT.search(agent):
        headers.setdefault("sub-expire", "true")


@router.api_route("/sub/{sid}-{token}", methods=["GET", "HEAD"])
@router.api_route("/api/connect/{sid}/{token}", methods=["GET", "HEAD"])
async def connection(sid: int, token: str, req: Request, d=D):
    public = origin()
    short = SHORT_PATH.fullmatch(req.url.path)
    if (
        not public
        or sid > 2147483647
        or not (short or CONNECT_PATH.fullmatch(req.url.path))
    ):
        raise HTTPException(404)
    item = (
        (
            await d.execute(
                select(
                    subs.c.link,
                    subs.c.id,
                    subs.c.end,
                    subs.c.status,
                    subs.c.transition,
                    subs.c.used,
                    subs.c.devices,
                    subs.c.traffic_cap,
                    tariffs.c.devices.label("plan_devices"),
                    tariffs.c.trial,
                    tariffs.c.name,
                    tariffs.c.traffic,
                    tariffs.c.days,
                    tariffs.c.enabled,
                )
                .join(tariffs, tariffs.c.id == subs.c.tid)
                .join(users, users.c.id == subs.c.uid)
                .where(
                    subs.c.id == sid,
                    subs.c.status.in_(["active", "expired"]),
                    ~users.c.blocked,
                )
            )
        )
        .mappings()
        .one_or_none()
    )
    if not item:
        raise HTTPException(404)
    url = reveal(item.link)
    if not allowed_upstream(url) or not hmac.compare_digest(token_for(sid, url), token):
        raise HTTPException(404)
    agent = req.headers.get("user-agent", "")
    if "telegrambot" in agent.lower():
        return Response(status_code=204, headers=PRIVATE)
    if item.status == "expired" or item.end <= now():
        if (
            req.method == "HEAD"
            or req.headers.get("x-hwid")
            or CLIENT.search(agent)
            or "text/html" not in req.headers.get("accept", "")
        ):
            return Response(status_code=404, headers=PRIVATE)
        bot = (env("BOT_USERNAME") or "").lstrip("@")
        renew = item.days and item.enabled and not item.trial
        action = f"renew_{sid}" if renew else "plans"
        label = "Продлить подписку" if renew else "Выбрать тариф"
        link = (
            f'<a href="https://t.me/{bot}?start={action}">{label}</a>'
            if re.fullmatch(r"[a-zA-Z0-9_]{3,32}", bot)
            else "Откройте SbaVPN в Telegram"
        )
        body = f"""<!doctype html><html lang="ru"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><title>SbaVPN</title><style>body{{background:#080808;color:white;font:18px system-ui;max-width:28em;margin:15vh auto;padding:24px}}a{{display:block;background:white;color:black;padding:16px;border-radius:16px;text-decoration:none;text-align:center}}</style><strong>SbaVPN</strong><h1>Срок подписки истёк</h1><p>Чтобы снова подключиться, откройте бота. После оплаты обновите профиль в VPN-приложении.</p>{link}</html>"""
        return Response(
            body,
            status_code=404,
            media_type="text/html",
            headers={
                **PRIVATE,
                "Content-Security-Policy": PRIVATE["Content-Security-Policy"]
                + "; style-src 'unsafe-inline'",
            },
        )
    if req.method == "HEAD":
        return Response(headers=PRIVATE)
    device = req.headers.get("x-hwid", "").strip() or CLIENT.search(agent)
    if not device:
        provider_import = bool(short and env("SUBSCRIPTION_PROVIDER_IMPORT") == "1")
        target = url if provider_import else f"{public}{req.url.path}"
        return await asyncio.to_thread(
            landing, target, item, provider_import=provider_import
        )
    # The provider decides whether this device can enroll; never synthesize identity.
    headers = {
        name: req.headers[name] for name in REQUEST_HEADERS if name in req.headers
    }
    if any(len(value) > 1024 for value in headers.values()):
        raise HTTPException(400)
    response = await forward(url, headers)
    if 200 <= response.status_code < 300 and item.days > 0 and not item.trial:
        supply_expiry(response.headers, item.end, agent)
    return response
