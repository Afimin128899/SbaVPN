import base64
from unittest.mock import AsyncMock
from urllib.parse import urlsplit

import httpx
import pytest
from sqlalchemy import insert, update
from sqlalchemy.ext.asyncio import create_async_engine

from backend.access import REASONS
from backend.api import app
from backend.connect import connect_url
from backend.core import cache, now, seal
from backend.schema import subs, tariffs, users

ORIGIN = "https://connect.example.invalid"
UPSTREAM = "https://provider.example.invalid/private/fixture"
REPLACEMENT = "https://provider.example.invalid/private/replacement"


@pytest.mark.asyncio
async def test_connect_flow(monkeypatch):
    monkeypatch.setenv("SUBSCRIPTION_CONNECT_PAGE", "1")
    monkeypatch.setenv("SUBSCRIPTION_PROVIDER_IMPORT", "0")
    monkeypatch.delenv("SBA_LINKS_SERVICE", raising=False)
    monkeypatch.setenv("DOMAIN", urlsplit(ORIGIN).netloc)
    monkeypatch.setenv("SUBSCRIPTION_UPSTREAM_HOSTS", "provider.example.invalid")
    monkeypatch.setattr(cache, "incr", AsyncMock(return_value=1))
    monkeypatch.setattr(cache, "expire", AsyncMock())
    monkeypatch.setattr(cache, "get", AsyncMock(return_value=1))

    db = create_async_engine("sqlite+aiosqlite://")
    monkeypatch.setattr(
        "backend.connect.resolve_public", AsyncMock(return_value="192.0.2.1")
    )
    original = seal(UPSTREAM)
    expiry = now() + 3600
    async with db.begin() as d:
        await d.run_sync(users.create)
        await d.run_sync(tariffs.create)
        await d.run_sync(subs.create)
        await d.execute(insert(users).values(id=1, created=now(), tg=17, invite="test"))
        await d.execute(
            insert(tariffs).values(
                id=1, created=now(), name="Test", plan="test", days=30
            )
        )
        await d.execute(
            insert(subs).values(
                id=1,
                created=now(),
                uid=1,
                tid=1,
                remote="test",
                status="active",
                end=expiry,
                link=original,
            )
        )

    monkeypatch.setattr("backend.connect.db", db)
    monkeypatch.setenv("BOT_USERNAME", "SbaTestBot")
    report = AsyncMock()
    monkeypatch.setattr("backend.connect.report_denial", report)
    notices = AsyncMock(return_value={})
    monkeypatch.setattr("backend.connect.recent_notices", notices)

    async def update_sub(**values):
        async with db.begin() as d:
            await d.execute(update(subs).where(subs.c.id == 1).values(**values))

    try:
        # Same provider URL, including after a renewal or storage re-encryption.
        url = connect_url(1, original)
        assert url == connect_url(1, seal(UPSTREAM))
        assert UPSTREAM not in url

        upstream_calls = []
        upstream_status = 200

        async def mock_upstream(transport, request):
            upstream_calls.append(request)
            assert request.headers["x-hwid"] == "test-device"
            assert request.headers["x-device-os"] == "Android"
            assert request.headers["user-agent"] == "Happ test"
            assert (
                "authorization" not in request.headers
                and "cookie" not in request.headers
            )
            return httpx.Response(
                upstream_status,
                content=b"fixture-provider-response",
                headers={
                    "profile-title": "Fixture",
                    "location": "https://never-follow.invalid",
                    "set-cookie": "upstream=not-ours",
                },
            )

        monkeypatch.setattr(
            httpx.AsyncHTTPTransport, "handle_async_request", mock_upstream
        )
        device = {
            "user-agent": "Happ test",
            "x-hwid": "test-device",
            "x-device-os": "Android",
            "cookie": "private=session",
            "authorization": "Bearer not-for-upstream",
        }
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url=ORIGIN
        ) as client:
            for name in ("clock", "devices", "key", "logo"):
                mark = await client.get("/api/connect/brand/" + name + ".png")
                assert (
                    mark.status_code == 200
                    and mark.headers["content-type"] == "image/png"
                )
                assert mark.content.startswith(b"\x89PNG")
            assert (
                await client.get("/api/connect/brand/unknown.png")
            ).status_code == 404
            preview = await client.get(url, headers={"user-agent": "TelegramBot"})
            assert preview.status_code == 204 and not preview.content
            response = await client.get(
                url, headers={"user-agent": "Mozilla/5.0", "accept": "text/html"}
            )
            assert response.status_code == 200 and UPSTREAM not in response.text
            for scheme in ("happ://add/", "incy://import/", "v2raytun://import/"):
                assert scheme + url in response.text
            assert "Не пересылайте" in response.text
            assert "прямую ссылку поставщика" not in response.text
            assert "Личная ссылка подписки" in response.text
            assert not upstream_calls and "location" not in response.headers
            assert response.headers["cache-control"] == "no-store"
            assert "noindex" in response.headers["x-robots-tag"]
            assert (await client.head(url, headers=device)).status_code == 200
            assert not upstream_calls
            report.assert_not_awaited()
            opened = await client.get(url, headers=device)
            assert (
                opened.status_code == 200
                and opened.content == b"fixture-provider-response"
            )
            assert opened.headers["profile-title"] == "Fixture"
            assert opened.headers["profile-web-page-url"] == url
            assert opened.headers["subscription-userinfo"] == f"expire={expiry}"
            assert opened.headers["sub-expire"] == "true"
            assert (
                opened.headers["support-url"]
                == "https://t.me/SbaTestBot?start=diagnose_1"
            )
            report.assert_not_awaited()
            assert opened.headers["content-type"].startswith("text/plain")
            assert (
                "location" not in opened.headers and "set-cookie" not in opened.headers
            )
            assert len(upstream_calls) == 1
            outbound = upstream_calls[0]
            assert (
                outbound.url.host == "192.0.2.1"
                and outbound.url.path == urlsplit(UPSTREAM).path
            )
            assert (
                outbound.headers["host"]
                == outbound.extensions["sni_hostname"]
                == urlsplit(UPSTREAM).hostname
            )
            monkeypatch.setenv("SUBSCRIPTION_PROVIDER_IMPORT", "1")
            short = connect_url(1, original)
            assert short.startswith(ORIGIN + "/sub/1-")
            assert (
                await client.get(short, headers={"user-agent": "TelegramBot"})
            ).status_code == 204
            from unittest.mock import patch

            import qrcode

            with patch("backend.connect.qrcode.make", wraps=qrcode.make) as qr:
                page = await client.get(short, headers={"user-agent": "Mozilla/5.0"})
                qr.assert_called_once_with(UPSTREAM, box_size=6, border=4)
            assert (
                "data:image/png;base64,iVBOR" in page.text
                and UPSTREAM + "</code>" in page.text
                and "прямую ссылку поставщика" in page.text
            )
            assert UPSTREAM not in (await client.get(url)).text
            assert len(upstream_calls) == 1
            assert (await client.get(short, headers=device)).content == opened.content
            upstream_status = 403
            denied = await client.get(url, headers=device)
            assert denied.status_code == 403 and denied.content == opened.content
            assert "subscription-userinfo" not in denied.headers
            assert "x-hwid-max-devices-reached" not in denied.headers
            assert "x-hwid-limit" not in denied.headers
            assert report.await_args.args[1] == "refused"
            assert (
                "лимит" not in base64.b64decode(denied.headers["announce"][7:]).decode()
            )
            assert denied.headers["announce-url"].endswith("start=diagnose_1")
            upstream_status = 302
            assert (await client.get(url, headers=device)).status_code == 502
            assert len(upstream_calls) == 4

            async def refresh(agent, metadata, *, status=200, body=b"fixture"):
                upstream = AsyncMock(
                    return_value=httpx.Response(status, content=body, headers=metadata)
                )
                monkeypatch.setattr(
                    httpx.AsyncHTTPTransport, "handle_async_request", upstream
                )
                result = await client.get(url, headers={**device, "user-agent": agent})
                upstream.assert_awaited_once()
                assert result.status_code == status and result.content == body
                return result

            provider_date = f"upload=42;download=314;total=1000;expire={expiry - 1}"
            native = await refresh(
                "Happ/4.0", {"subscription-userinfo": provider_date, "sub-expire": "0"}
            )
            assert native.headers["subscription-userinfo"] == provider_date
            assert native.headers["sub-expire"] == "0"

            usage = "upload=42; download=314; total=1000"
            native = await refresh(
                "INCY/3.0/Android",
                {
                    "subscription-userinfo": usage + "; expire=unknown",
                    "expiry-banner-text": "Check your plan",
                    "new-url": "https://different.example.invalid",
                },
            )
            assert (
                native.headers["subscription-userinfo"] == f"{usage}; expire={expiry}"
            )
            assert native.headers["expiry-banner-text"] == "Check your plan"
            assert "sub-expire" not in native.headers
            assert "new-url" not in native.headers

            hidden = await refresh("INCY/3.0", {"subscription-userinfo": "0"})
            assert hidden.headers["subscription-userinfo"] == "0"
            assert "sub-expire" not in hidden.headers

            limit = {
                "X-HWID-Max-Devices-Reached": "true",
                "X-HWID-Limit": "true",
                "X-Unrelated-Header": "ignore",
            }
            denied = await refresh("v2RayTun/5.0", limit, status=403, body=b"")
            assert denied.headers["x-hwid-max-devices-reached"] == "true"
            assert denied.headers["x-hwid-limit"] == "true"
            assert "x-unrelated-header" not in denied.headers
            assert report.await_args.args[1] == "limit"
            assert (
                "лимит устройств"
                in base64.b64decode(denied.headers["announce"][7:]).decode()
            )
            assert (
                base64.b64decode(denied.headers["profile-title"][7:]).decode()
                == "SbaVPN · Лимит устройств"
            )
            assert denied.headers["profile-web-page-url"] == url
            assert denied.headers["support-url"].endswith("start=devices_1")
            notices.return_value = {1: REASONS["limit"]}
            browser = await client.get(url, headers={"accept": "text/html"})
            assert "Достигнут лимит устройств." in browser.text
            assert "start=diagnose_1" in browser.text
            assert (
                "start=devices_1" in browser.text
                and "<h1>Лимит устройств</h1>" in browser.text
            )
            assert "happ://" not in browser.text and "data:image" not in browser.text
            # The ordinary upstream still decides whether an already registered device can refresh.
            allowed = await refresh("Happ", {}, body=b"permitted")
            assert "profile-title" not in allowed.headers
            notices.return_value = {1: REASONS["full"]}
            assert "Лимит устройств" in (await client.get(short)).text
            stale = await refresh("Happ", {}, status=403, body=b"")
            assert stale.headers["support-url"].endswith("start=devices_1")
            notices.return_value = {}
            assert "subscription-userinfo" not in denied.headers
            marked = await refresh("Happ/4.0", limit)
            assert "subscription-userinfo" not in marked.headers
            assert "sub-expire" not in marked.headers

            empty_limit = await refresh("INCY", limit, body=b"")
            assert empty_limit.headers["x-hwid-limit"] == "true"
            assert "subscription-userinfo" not in empty_limit.headers
            missing = await refresh("Happ", {"X-Hwid-Required": "1"}, status=403)
            assert report.await_args.args[1] == "hwid"
            assert "HWID" in base64.b64decode(missing.headers["announce"][7:]).decode()
            original_announce = await refresh("Happ", {**limit, "announce": "original"})
            assert original_announce.headers["announce"] == "original"
            assert "announce-url" not in original_announce.headers
            native_title = await refresh(
                "Happ", {b"profile-title": "Основная".encode()}
            )
            assert native_title.headers["profile-title"] == "Основная"
            for days, trial in ((0, False), (3, True)):
                async with db.begin() as d:
                    await d.execute(
                        update(tariffs)
                        .where(tariffs.c.id == 1)
                        .values(days=days, trial=trial)
                    )
                other = await refresh("Happ/4.0", {})
                assert "subscription-userinfo" not in other.headers
                assert "sub-expire" not in other.headers
            async with db.begin() as d:
                await d.execute(
                    update(tariffs)
                    .where(tariffs.c.id == 1)
                    .values(days=30, trial=False)
                )

            async def no_hwid(transport, request):
                assert request.headers["user-agent"] == "Happ/3.1"
                assert "x-hwid" not in request.headers
                return httpx.Response(
                    200,
                    content=b"provider config",
                    headers={"subscription-userinfo": "expire=101"},
                )

            monkeypatch.setattr(
                httpx.AsyncHTTPTransport, "handle_async_request", no_hwid
            )
            for address in [url, short]:
                answer = await client.get(address, headers={"User-Agent": "Happ/3.1"})
                assert answer.content == b"provider config"
                assert answer.headers["subscription-userinfo"] == "expire=101"
            monkeypatch.setattr(
                httpx.AsyncHTTPTransport,
                "handle_async_request",
                AsyncMock(
                    return_value=httpx.Response(200, content=b"<html>not config</html>")
                ),
            )
            assert (await client.get(short, headers=device)).status_code == 502
            monkeypatch.setattr(
                httpx.AsyncHTTPTransport,
                "handle_async_request",
                AsyncMock(return_value=httpx.Response(200, content=b"")),
            )
            assert (await client.get(short, headers=device)).status_code == 502
            assert (
                await client.get(url[:-1] + ("f" if url[-1] != "f" else "0"))
            ).status_code == 404

            await update_sub(end=expiry + 3600, link=seal(UPSTREAM))
            assert (await client.get(url)).status_code == 200
            await update_sub(end=now() - 1)
            expired = await client.get(short, headers={"accept": "text/html"})
            assert expired.status_code == 404 and "Срок подписки истёк" in expired.text
            assert UPSTREAM not in expired.text and "data:image" not in expired.text
            refused = await client.get(short, headers=device)
            assert refused.status_code == 404 and not refused.content
            assert "<h1>Подписка истекла</h1>" in expired.text
            assert (
                "Выбрать тариф" in expired.text
                and "Продлить подписку" not in expired.text
            )
            assert (
                base64.b64decode(refused.headers["profile-title"][7:]).decode()
                == "SbaVPN · Подписка истекла"
            )
            assert refused.headers["profile-web-page-url"] == short
            assert "subscription-userinfo" not in refused.headers
            assert "sub-expire" not in refused.headers
            assert (await client.get(url)).status_code == 404
            assert report.await_args.args[1] == "expired"
            assert (
                "неактивна"
                in base64.b64decode(refused.headers["announce"][7:]).decode()
            )
            report.reset_mock()
            await update_sub(end=expiry, transition=True)
            for address in [url, short]:
                transition_page = await client.get(
                    address, headers={"user-agent": "Mozilla/5.0"}
                )
                assert transition_page.status_code == 200
                assert (
                    "Постоянная ссылка при переходе не меняется" in transition_page.text
                )
            for agent in ("Happ/4.0", "INCY/2.0", "v2RayTun/5.0"):

                async def provider_refresh(transport, request):
                    assert request.headers["user-agent"] == agent
                    assert request.headers["x-hwid"] == "transition-device"
                    return httpx.Response(200, content=b"transition fixture")

                monkeypatch.setattr(
                    httpx.AsyncHTTPTransport, "handle_async_request", provider_refresh
                )
                refreshed = await client.get(
                    url, headers={"user-agent": agent, "x-hwid": "transition-device"}
                )
                assert refreshed.content == b"transition fixture"
                assert "location" not in refreshed.headers
            await update_sub(transition=False, status="frozen")
            assert (await client.get(url)).status_code == 404
            paused = await client.get(url, headers={"accept": "text/html"})
            assert paused.status_code == 404 and "приостановлена" in paused.text
            assert "start=renew" not in paused.text and UPSTREAM not in paused.text
            report.assert_not_awaited()
            await update_sub(status="active")
            async with db.begin() as d:
                await d.execute(
                    update(users).where(users.c.id == 1).values(blocked=True)
                )
            assert (await client.get(url, headers=device)).status_code == 404
            async with db.begin() as d:
                await d.execute(
                    update(users).where(users.c.id == 1).values(blocked=False)
                )
            replacement = seal(REPLACEMENT)
            await update_sub(link=replacement)
            assert (await client.get(url)).status_code == 404
            assert (await client.get(connect_url(1, replacement))).status_code == 200

            assert len(upstream_calls) == 4
            report.assert_not_awaited()
            monkeypatch.setenv(
                "SUBSCRIPTION_UPSTREAM_HOSTS", "different.example.invalid"
            )
            assert connect_url(1, replacement) == ""
            assert (await client.get(url, headers=device)).status_code == 404
            monkeypatch.setenv("SUBSCRIPTION_CONNECT_PAGE", "0")
            assert connect_url(1, replacement) == ""
            assert (await client.get(url)).status_code == 404
    finally:
        await db.dispose()


@pytest.mark.asyncio
async def test_reject_private_dns(monkeypatch):
    import asyncio

    from backend.connect import resolve_public

    for ip in (
        "127.0.0.1",
        "169.254.169.254",
        "10.0.0.1",
        "::1",
        "fc00::1",
        "::ffff:127.0.0.1",
        "224.0.0.1",
    ):
        monkeypatch.setattr(
            asyncio.get_running_loop(),
            "getaddrinfo",
            AsyncMock(return_value=[(0, 0, 0, "", (ip, 443))]),
        )
        with pytest.raises(ValueError):
            await resolve_public("provider.example.invalid")


def test_public_actions(monkeypatch):
    from types import SimpleNamespace

    from backend.connect import landing

    monkeypatch.setenv("BOT_USERNAME", "test_bot")
    item = SimpleNamespace(
        id=5,
        name="<Test>",
        devices=2,
        days=30,
        traffic=10 * 2**30,
        traffic_cap=0,
        end=now() + 3600,
        trial=False,
        enabled=True,
    )
    html = landing(UPSTREAM, item).body.decode()
    assert "start=renew_5" in html and "start=packs_5" in html
    assert "10 ГБ" in html and "&lt;Test&gt;" in html
    item.trial = True
    html = landing(UPSTREAM, item).body.decode()
    assert (
        "start=plans" in html
        and "start=renew_" not in html
        and "start=packs_" not in html
    )
