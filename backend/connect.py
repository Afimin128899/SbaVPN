"""Private subscription URLs that preserve device binding on the upstream."""

import asyncio
import base64
import hmac
import io
import ipaddress
import json
import re
import socket
from html import escape
from pathlib import Path
from secrets import token_urlsafe
from urllib.parse import urlsplit

import httpx
import qrcode
from cryptography.fernet import InvalidToken
from fastapi import APIRouter, HTTPException, Request, Response
from sqlalchemy import select

from backend.access import (
    REASONS,
    access_open,
    deadline,
    recent_notices,
    report_denial,
    subscription_state,
)
from backend.core import db, digest, env, now, reveal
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
    "x-app-version",
)
RESPONSE_HEADERS = (
    "profile-title",
    "profile-update-interval",
    "profile-web-page-url",
    "subscription-userinfo",
    "sub-expire",
    "sub-expire-button-link",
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


def provider_url(encrypted_link):
    try:
        url = reveal(encrypted_link)
    except (InvalidToken, UnicodeError):
        return ""
    return url if url and https_url(url) else ""


def profile_links(sid, encrypted_link):
    """The copy button and locally generated QR must always encode the same URL."""
    url = provider_url(encrypted_link)
    public = origin()
    if not public or not url or not allowed_upstream(url):
        return url, ""
    if env("SUBSCRIPTION_PROVIDER_IMPORT") == "1" or env("SBA_LINKS_SERVICE") == "1":
        link = f"{public}/sub/{sid}-{token_for(sid, url)}"
    else:
        link = f"{public}/api/connect/{sid}/{token_for(sid, url)}"
    return link, link


def connect_url(sid, encrypted_link):
    return profile_links(sid, encrypted_link)[1]


def bot_url(action):
    bot = (env("BOT_USERNAME") or "").lstrip("@")
    if re.fullmatch(r"[a-zA-Z0-9_]{3,32}", bot):
        return f"https://t.me/{bot}?start={action}"
    return ""


_LANDING = (
    Path(__file__)
    .with_name("connect.html")
    .read_text()
    .replace(
        "__GUIDE__",
        json.dumps(
            json.loads(Path("web/src/guide.json").read_text()), ensure_ascii=False
        ).replace("<", r"\u003c"),
    )
    .replace(
        "__WAVE__", base64.b64encode(Path("assets/50_wave.png").read_bytes()).decode()
    )
    .replace(
        "__LOGO__", base64.b64encode(Path("assets/28_logo.png").read_bytes()).decode()
    )
)


def landing(link, item, *, provider_import=False, notice=""):
    transition = getattr(item, "transition", False)
    until = deadline(item.end) if item.days else "Бессрочно"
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

        action("diagnose", "Диагностика")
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
            "Постоянная ссылка при переходе не меняется.</p>"
            if transition
            else "",
        )
        .replace(
            "__IMPORT_NOTE__",
            "<p>Этот способ добавляет прямую ссылку поставщика. "
            "В приложении будет сохранён его домен, а не адрес SbaVPN.</p>"
            if provider_import
            else "",
        )
        .replace(
            "__NOTICE__",
            f'<p class="notice" role="status">{escape(notice)}</p>' if notice else "",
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
                (not body.strip() and not device_problem(upstream.headers))
                or "text/html" in upstream.headers.get("content-type", "").lower()
                or body.lstrip().lower().startswith((b"<!doctype html", b"<html"))
            ):
                raise HTTPException(502)
            # HTTPX may decode UTF-8 header values. Preserve the actual octets
            # through Starlette's Latin-1 header interface (e.g. Cyrillic titles).
            metadata = {
                name: upstream.headers.get_list(name)[0]
                .encode(upstream.headers.encoding)
                .decode("latin-1")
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


def device_problem(headers):
    for name in (*DEVICE_LIMIT_HEADERS, "x-hwid-required"):
        if headers.get(name, "").strip().lower() in ("true", "1"):
            return "hwid" if name == "x-hwid-required" else "limit"
    return ""


def app_notice(headers, sid, message):
    # Some clients ignore headers on HTTP errors. The same message is also
    # available through the signed page and the owner's Telegram account.
    if "announce" not in headers:
        headers["announce"] = "base64:" + base64.b64encode(message.encode()).decode()
        if link := bot_url(f"diagnose_{sid}"):
            headers.setdefault("announce-url", link)


def supply_expiry(headers, end, agent):
    raw = headers.get("subscription-userinfo", "")
    if raw.strip() == "0":
        # INCY documents this value as an explicit opt-out of subscription info.
        return
    if device_problem(headers):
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


def restriction(item, reason):
    if reason in ("limit", "full"):
        return (
            "Лимит устройств",
            REASONS[reason],
            f"devices_{item.id}",
            "Управлять устройствами",
        )
    if reason == "expired":
        text = "Срок подписки истёк. После активации доступа обновите профиль в VPN-приложении."
        if item.days and item.enabled and not item.trial and not item.transition:
            return "Подписка истекла", text, f"renew_{item.id}", "Продлить подписку"
        return "Подписка истекла", text, "plans", "Выбрать тариф"
    if reason == "hwid":
        return "Нужен HWID", REASONS[reason], f"diagnose_{item.id}", "Диагностика"
    if reason == "refused":
        return (
            "Проверьте подключение",
            REASONS[reason],
            f"diagnose_{item.id}",
            "Диагностика",
        )
    return (
        "Подписка неактивна",
        REASONS[reason],
        f"diagnose_{item.id}",
        "Проверить подписку",
    )


def status_headers(headers, item, reason, page):
    title, text, action, label = restriction(item, reason)
    app_notice(
        headers, item.id, ("Подписка неактивна. " if reason == "expired" else "") + text
    )
    # Native apps that support these fields get an actionable profile title and URL.
    # A rejected request must never be replaced with a dummy VPN server or a success.
    if reason in ("limit", "full", "expired", "frozen", "unavailable"):
        headers["profile-title"] = (
            "base64:" + base64.b64encode(("SbaVPN · " + title).encode()).decode()
        )
    headers["profile-web-page-url"] = page
    if action_url := bot_url(action):
        headers["support-url"] = action_url
        if reason == "expired":
            headers["sub-expire-button-link"] = action_url


_RESTRICTED = Path(__file__).with_name("restricted.html").read_text()
_BRAND = {
    key: Path("assets", name).read_bytes()
    for key, name in (
        ("logo", "28_logo.png"),
        ("clock", "45_clock.png"),
        ("devices", "47_devices.png"),
        ("key", "46_key.png"),
    )
}


@router.get("/api/connect/brand/{name}.png")
async def brand_mark(name: str):
    # Public marks only. Keep the signed restriction page free of QR codes and profiles.
    if name not in _BRAND:
        raise HTTPException(404)
    return Response(
        _BRAND[name],
        media_type="image/png",
        headers={**PRIVATE, "Cache-Control": "public, max-age=86400"},
    )


def restriction_page(item, reason):
    title, text, action, label = restriction(item, reason)
    limited = reason in ("limit", "full")
    detail = ""
    if limited:
        detail = "После отключения старого устройства обновите подписку в приложении. Ссылка останется прежней."
    elif reason == "expired" and item.days and 0 < item.end <= now():
        detail = "Доступ закончился " + deadline(item.end)
    actions = []
    if url := bot_url(action):
        actions.append(f'<a href="{url}">{label}</a>')
    if limited and (url := bot_url(f"diagnose_{item.id}")):
        actions.append(f'<a href="{url}">Диагностика</a>')
    if not actions:
        actions.append("<p>Откройте раздел «Мои подписки» в SbaVPN.</p>")
    nonce = token_urlsafe()
    mark = "devices" if limited else "clock" if reason == "expired" else "key"
    body = (
        _RESTRICTED.replace("__NONCE__", nonce)
        .replace("__SID__", str(item.id))
        .replace("__MARK__", mark)
        .replace("__TITLE__", escape(title))
        .replace("__MESSAGE__", escape(text))
        .replace("__DETAIL__", escape(detail))
        .replace("__ACTIONS__", "".join(actions))
    )
    policy = (
        PRIVATE["Content-Security-Policy"]
        + f"; form-action 'none'; img-src 'self'; style-src 'nonce-{nonce}'"
    )
    return Response(
        body,
        status_code=200 if limited else 404,
        media_type="text/html",
        headers={**PRIVATE, "Content-Security-Policy": policy},
    )


@router.api_route("/sub/{sid}-{token}", methods=["GET", "HEAD"])
@router.api_route("/api/connect/{sid}/{token}", methods=["GET", "HEAD"])
async def connection(sid: int, token: str, req: Request):
    public = origin()
    short = SHORT_PATH.fullmatch(req.url.path)
    if (
        not public
        or sid > 2147483647
        or not (short or CONNECT_PATH.fullmatch(req.url.path))
    ):
        raise HTTPException(404)
    # Do not keep a pool connection checked out through DNS, upstream reads or QR generation.
    async with db.connect() as d:
        item = (
            (
                await d.execute(
                    select(
                        subs.c.link,
                        subs.c.id,
                        subs.c.uid,
                        users.c.alerts,
                        users.c.access_alerts,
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
                        ~users.c.blocked,
                    )
                )
            )
            .mappings()
            .one_or_none()
        )
    if not item:
        raise HTTPException(404)
    url = provider_url(item.link)
    if not allowed_upstream(url) or not hmac.compare_digest(token_for(sid, url), token):
        raise HTTPException(404)
    agent = req.headers.get("user-agent", "")
    if "telegrambot" in agent.lower():
        return Response(status_code=204, headers=PRIVATE)
    device = req.headers.get("x-hwid", "").strip() or CLIENT.search(agent)
    stamp = now()
    page = f"{public}{req.url.path}"
    if not access_open(item.status, item.end, stamp):
        state = subscription_state(item.status, item.end, item.days, stamp)
        reason = state if state in ("expired", "frozen") else "unavailable"
        if device and req.method == "GET":
            await report_denial(item, reason)
            response = Response(status_code=404, headers=PRIVATE)
            status_headers(response.headers, item, reason, page)
            return response
        if (
            req.method == "HEAD"
            or "text/html" not in req.headers.get("accept", "").lower()
        ):
            return Response(status_code=404, headers=PRIVATE)
        return restriction_page(item, reason)
    if req.method == "HEAD":
        return Response(headers=PRIVATE)
    if not device:
        provider_import = bool(short and env("SUBSCRIPTION_PROVIDER_IMPORT") == "1")
        target = url if provider_import else f"{public}{req.url.path}"
        notices = await recent_notices([item], include_slots=True)
        for cause in ("limit", "full"):
            if not item.transition and notices.get(sid) == REASONS[cause]:
                return restriction_page(item, cause)
        return await asyncio.to_thread(
            landing,
            target,
            item,
            provider_import=provider_import,
            notice=notices.get(sid, ""),
        )
    # The provider decides whether this device can enroll; never synthesize identity.
    headers = {
        name: req.headers[name] for name in REQUEST_HEADERS if name in req.headers
    }
    if any(len(value) > 1024 for value in headers.values()):
        raise HTTPException(400)
    response = await forward(url, headers)
    # Do not turn a generic 403 into a false diagnosis, or an error into a VPN profile.
    failure = device_problem(response.headers)
    if failure or response.status_code == 403:
        reason = failure or "refused"
        if (
            reason == "refused"
            and (await recent_notices([item])).get(sid) == REASONS["full"]
        ):
            reason = "full"
        status_headers(response.headers, item, reason, page)
        if reason != "full":
            await report_denial(item, reason)
    elif 200 <= response.status_code < 300:
        # The saved profile must point to the same signed page if access changes later.
        response.headers["profile-web-page-url"] = page
        if support := bot_url(f"diagnose_{sid}"):
            response.headers.setdefault("support-url", support)
        if item.days > 0 and not item.trial:
            supply_expiry(response.headers, item.end, agent)
            if (
                item.enabled
                and not item.transition
                and response.headers.get("sub-expire", "").lower() in ("true", "1")
                and response.headers.get("subscription-userinfo", "").strip() != "0"
                and (renew := bot_url(f"renew_{sid}"))
            ):
                response.headers.setdefault("sub-expire-button-link", renew)
    return response
