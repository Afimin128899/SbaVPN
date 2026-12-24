import hashlib
import hmac
import json
from unittest.mock import AsyncMock
from urllib.parse import urlencode
from uuid import uuid4

import httpx
import pytest
import pytest_asyncio
from fastapi import HTTPException
from sqlalchemy import text

from backend.api import app
from backend.auth import code_for, initdata
from backend.core import (
    add,
    cache,
    count,
    db,
    edit,
    enqueue,
    env,
    now,
    one,
    register,
    reveal,
    seal,
)
from backend.integrations.hexpartners import HexPartnersClient, ProviderError, hexapi
from backend.integrations.payments import Crypto
from backend.sales import checkout, fulfill, owned, reward, stars
from backend.schema import (
    admins,
    audit,
    casts,
    deliveries,
    jobs,
    notes,
    orders,
    payments,
    promos,
    providers,
    refs,
    rewards,
    roles,
    settings,
    subs,
    tariffs,
    users,
)
from backend.workers.main import schedule, tick
from bot.main import page

pytestmark = pytest.mark.asyncio


@pytest_asyncio.fixture(autouse=True)
async def isolated(monkeypatch):
    assert env("APP_ENV") == "test" and db.url.database == "sba_test"
    await cache.delete("export-limit:1")
    monkeypatch.setenv("HEXPARTNERS_API_KEY", "sb_test_only")
    monkeypatch.setenv("CRYPTO_TOKEN", "test_only")
    async with db.begin() as d:
        await d.execute(
            text(
                "TRUNCATE users, tariffs, payment_providers, promo_codes, settings, background_jobs, api_logs, broadcasts, admin_roles RESTART IDENTITY CASCADE"
            )
        )
    await cache.aclose()
    await cache.connection_pool.disconnect()
    yield
    await db.dispose()
    await cache.aclose()
    await cache.connection_pool.disconnect()


def signed(age=0):
    v = {
        "auth_date": str(now() - age),
        "user": json.dumps({"id": 123, "first_name": "Joe"}),
        "query_id": uuid4().hex,
    }
    key = hmac.digest(b"WebAppData", env("BOT_TOKEN").encode(), "sha256")
    v["hash"] = hmac.new(
        key, "\n".join(f"{k}={v[k]}" for k in sorted(v)).encode(), "sha256"
    ).hexdigest()
    return urlencode(v)


def client(channel="site"):
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="https://test.local",
        headers={
            "Origin": "https://test.local",
            "X-Sba": channel,
            "X-Real-IP": uuid4().hex,
        },
    )


async def test_auth():
    raw = signed()
    assert initdata(raw)[0]["id"] == 123
    for bad in [raw + "x", signed(305), raw + "&auth_date=0"]:
        with pytest.raises(HTTPException):
            initdata(bad)
    async with client("mini") as c:
        assert (await c.post("/api/login", json={"data": raw})).status_code == 200
        assert (await c.post("/api/login", json={"data": raw})).status_code == 401
        assert (await c.get("/api/me")).json()["user"]["tg"] == 123
        assert (await c.get("/api/admin/dashboard")).status_code == 403
        assert (
            await c.post("/api/logout", headers={"origin": "https://bad.test"})
        ).status_code == 403
    async with client() as c:
        code = await code_for(1)
        assert (await c.post("/api/login", json={"data": code})).status_code == 200
        assert (await c.post("/api/login", json={"data": code})).status_code == 401
        assert (await c.get("/api/me")).json()["user"]["tg"] == 123
        i = (await c.post("/api/tickets", json={"body": "test"})).json()
        assert (await c.get(f"/api/tickets/{i}")).json()[0]["body"] == "test"


async def test_navigation():
    async with db.begin() as d:
        u = await register(d, 1, "Joe")
        assert (await register(d, 1, "Joe", ref=u.invite)).id == u.id
        assert await count(d, refs) == 0
        for k in [
            "menu",
            "balance",
            "profile",
            "buy",
            "subscriptions",
            "settings",
            "help",
            "news",
            "referral",
            "support",
            "connect",
        ]:
            _, _, buttons = await page(d, u, k)
            assert buttons and (k == "menu" or buttons[-1][0].callback_data == "menu")


async def setup(d, monkeypatch):
    parent = await register(d, 1, "P")
    u = await register(d, 2, "U", ref=parent.invite)
    await add(
        d, settings, key="referral", value=dict(currency="XTR", percent=10, first=2)
    )
    await add(d, providers, name="stars", enabled=True)
    await add(
        d,
        tariffs,
        plan="plan",
        name="Test",
        days=30,
        devices=2,
        cost=100,
        prices={"stars": 100},
        enabled=True,
    )
    await add(d, promos, code="A", percent=20)
    monkeypatch.setattr(
        hexapi,
        "plans",
        AsyncMock(
            return_value=dict(
                plans=[
                    dict(
                        plan_uuid="plan",
                        days=30,
                        devices=2,
                        price_minor=100,
                        managed_devices_available=True,
                    )
                ]
            )
        ),
    )
    monkeypatch.setattr(
        hexapi,
        "balance",
        AsyncMock(return_value=dict(spendable_minor=1000, spendable_usd="10.00")),
    )
    return u


async def test_sale(monkeypatch):
    async with db.begin() as d:
        u = await setup(d, monkeypatch)
        with pytest.raises(HTTPException):
            await checkout(d, u.id, 1, "stars", "site")
        order = await checkout(d, u.id, 1, "stars", "mini", "a")
        assert order["amount"] == 80
        with pytest.raises(HTTPException):
            await checkout(d, u.id, 1, "stars", "mini", "A")
        with pytest.raises(HTTPException):
            await stars(d, u.tg, order["ref"], 79, "XTR", "wrong")
        assert await count(d, payments) == 0
        for _ in range(2):
            await stars(d, u.tg, order["ref"], 80, "XTR", "charge")
        assert await count(d, payments) == 1
        o = await one(d, orders)
        v = dict(
            subscription_id="id",
            subscription_url="https://example.invalid/test",
            status="active",
            end_date="2031-02-01T00:00:00Z",
            devices=2,
            plan_uuid="plan",
            is_trial=False,
        )
        monkeypatch.setattr(hexapi, "issue", AsyncMock(side_effect=ProviderError()))
        with pytest.raises(ProviderError):
            await fulfill(d, o)
        assert (await one(d, orders)).status == "paid"
        monkeypatch.setattr(hexapi, "issue", AsyncMock(return_value=v))
        await fulfill(d, o)
        await fulfill(d, await one(d, orders))
        await reward(d, o)
        await reward(d, o)
        assert (await one(d, rewards)).amount == 10 and await count(d, rewards) == 1
        s = await one(d, subs)
        assert (
            s.link != v["subscription_url"] and reveal(s.link) == v["subscription_url"]
        )
        with pytest.raises(HTTPException):
            await owned(d, 1, s.id)
        monkeypatch.setattr(hexapi, "info", AsyncMock(return_value=v))
        monkeypatch.setattr(hexapi, "quote", AsyncMock(return_value=100))
        new = await checkout(d, u.id, 1, "stars", "mini", renew=s.id)
        await stars(d, u.tg, new["ref"], 100, "XTR", "new")
        v["end_date"] = "2032-01-01T00:00:00Z"
        await fulfill(d, await one(d, orders, orders.c.ref == new["ref"]))
        assert (await one(d, subs)).end > s.end and await count(d, subs) == 1


async def test_hex(monkeypatch):
    monkeypatch.setenv("VPN_API_KEY", "test_only")
    for status, code in [
        (401, "authorization"),
        (429, "rate_limited"),
        (503, "unavailable"),
    ]:
        client = HexPartnersClient(
            httpx.MockTransport(lambda r: httpx.Response(status))
        )
        with pytest.raises(ProviderError) as e:
            await client.balance()
        assert e.value.code == code

    def handler(r):
        if r.url.path.endswith("/operations/key"):
            return httpx.Response(404, json={"error_code": "operation_not_found"})
        assert r.url.path == "/api/v1/vpn/subscriptions"
        assert json.loads(r.content) == dict(
            custom_id="key",
            plan_uuid="p",
            managed_devices=True,
            max_charge_minor=100,
            external_user_id="sba-1",
        )
        return httpx.Response(201, json={"subscription": {"subscription_id": "id"}})

    from types import SimpleNamespace

    assert (
        await HexPartnersClient(httpx.MockTransport(handler)).issue(
            SimpleNamespace(
                ref="key",
                uid=1,
                cost=100,
                renew=None,
                snapshot=dict(trial=False, plan="p"),
            )
        )
    )["subscription_id"] == "id"


async def test_hooks(monkeypatch):
    async with db.begin() as d:
        u = await setup(d, monkeypatch)
        await add(
            d,
            orders,
            uid=u.id,
            tid=1,
            ref="ref",
            status="pending",
            amount=1000000,
            currency="USDT",
            method="usdt",
            provider_id="8",
        )
    v = {
        "items": [
            dict(invoice_id=8, payload="ref", asset="USDT", amount="2", status="paid")
        ]
    }
    monkeypatch.setattr(Crypto, "request", AsyncMock(return_value=v))
    raw = b'{"payload":{"invoice_id":8}}'
    sig = hmac.new(hashlib.sha256(b"test_only").digest(), raw, "sha256").hexdigest()
    async with client() as c:

        async def send(value):
            return (
                await c.post(
                    "/api/hooks/crypto",
                    content=raw,
                    headers={"crypto-pay-api-signature": value},
                )
            ).status_code

        assert await send("bad") == 403
        assert await send(sig) == 409
        v["items"][0]["amount"] = "1"
        assert await send(sig) == await send(sig) == 200
    async with db.begin() as d:
        assert (
            await count(d, payments) == 1
            and await count(d, jobs, jobs.c.kind == "issue") == 1
        )


async def test_admin():
    from fastapi import Response

    from backend.auth import session

    async with db.begin() as d:
        u = await register(d, 1, "Owner")
        await register(d, 2, "User")
        rid = await add(d, roles, role="owner")
        await add(d, admins, uid=u.id, role_id=rid, password="x", otp="x")
        response = Response()
        await session(d, response, u.id, "admin")
    async with client("admin") as c:
        c.headers["cookie"] = response.headers["set-cookie"].split(";")[0]
        assert (await c.get("/api/admin/dashboard")).status_code == 200
        assert (
            await c.post("/api/admin/action/block", json={"id": 2})
        ).status_code == 200
    async with db.begin() as d:
        assert (await one(d, users, users.c.id == 2)).blocked and await count(
            d, audit
        ) > 0


async def test_scheduler(monkeypatch):
    await schedule()
    await schedule()
    monkeypatch.setattr(
        hexapi, "balance", AsyncMock(return_value={"spendable_usd": "10.00"})
    )
    assert await tick(None)
    assert not await tick(None)


async def test_queue_retry(monkeypatch):
    async with db.begin() as d:
        u = await setup(d, monkeypatch)
        await add(
            d,
            orders,
            ref="retry",
            uid=u.id,
            tid=1,
            method="free",
            currency="FREE",
            status="paid",
            snapshot={"extra": 0},
        )
        await enqueue(d, "issue", 1)
        await enqueue(d, "issue", 1)
    monkeypatch.setattr(hexapi, "issue", AsyncMock(side_effect=ProviderError()))
    assert await tick(None)
    async with db.begin() as d:
        j = await one(d, jobs)
        assert j.attempts == 1 and not j.done and await count(d, jobs) == 1
        await edit(d, jobs, j.id, due=0)
    monkeypatch.setattr(
        hexapi,
        "issue",
        AsyncMock(
            return_value=dict(
                subscription_id="id",
                subscription_url="https://example.invalid/test",
                status="active",
                end_date="2031-02-01T00:00:00Z",
                devices=2,
            )
        ),
    )
    assert await tick(None)
    async with db.begin() as d:
        assert (await one(d, orders)).status == "issued" and await count(d, subs) == 1


async def test_expiry_and_consent(monkeypatch):
    async with db.begin() as d:
        u = await setup(d, monkeypatch)
        await edit(d, users, u.id, marketing=True)
        await add(d, casts, segment="all", body="test")
        await add(
            d,
            subs,
            uid=u.id,
            tid=1,
            remote="s",
            status="active",
            end=now() + 80000,
            synced=now(),
        )
        i = await one(d, subs)
        await edit(d, subs, i.id, created=now() - 7 * 86400)
    await schedule()
    await schedule()
    async with db.begin() as d:
        assert await count(d, notes) == 1 and await count(d, deliveries) == 1
        assert (await one(d, deliveries)).uid == u.id


async def test_admin_totp():
    from backend.auth import PasswordHasher, pyotp

    key = pyotp.random_base32()
    async with db.begin() as d:
        u = await register(d, 1, "Admin")
        r = await add(d, roles, role="support")
        await add(
            d,
            admins,
            uid=u.id,
            role_id=r,
            password=PasswordHasher().hash("test-password"),
            otp=seal(key),
        )
    async with client("admin") as c:

        async def login(otp):
            return await c.post(
                "/api/login",
                json={
                    "data": await code_for(u.id),
                    "password": "test-password",
                    "otp": otp,
                },
            )

        assert (await login("bad")).status_code == 403
        assert (await login(pyotp.TOTP(key).now())).status_code == 200
        assert (await c.get("/api/admin/dashboard")).status_code == 403
        assert (await c.get("/api/admin/support_tickets")).status_code == 200


async def test_hex_hook(monkeypatch):
    monkeypatch.setenv("VPN_API_KEY", "test_only")
    monkeypatch.setenv("HEXPARTNERS_WEBHOOK_SECRET", "sample")
    async with db.begin() as d:
        u = await setup(d, monkeypatch)
        await add(
            d,
            subs,
            uid=u.id,
            tid=1,
            remote="s",
            status="active",
            end=now() + 80000,
            synced=now(),
        )
    raw = b'{"event_id":"42","event":"subscription.expired","subscription":{"subscription_id":"s"}}'
    async with client() as c:
        for offset, status in [(400, 401), (0, 200), (0, 200)]:
            t = str(now() - offset)
            sig = hmac.new(b"sample", t.encode() + b"." + raw, "sha256").hexdigest()
            r = await c.post(
                "/api/hooks/hex",
                headers={"X-Webhook-Timestamp": t, "X-Signature-V2": "sha256=" + sig},
                content=raw,
            )
            assert r.status_code == status
    async with db.begin() as d:
        assert await count(d, jobs) == 1 and (await one(d, jobs)).kind == "sync"
        assert (await one(d, subs)).status == "active"


async def test_device_access(monkeypatch):
    async with db.begin() as d:
        u = await setup(d, monkeypatch)
        await add(
            d,
            subs,
            uid=u.id,
            tid=1,
            remote="s",
            status="active",
            end=now() + 80000,
            synced=now(),
        )
    monkeypatch.setattr(
        hexapi,
        "devices",
        AsyncMock(return_value=[dict(name="Linux", id=7, ip="private")]),
    )
    async with client() as c:
        await c.post("/api/login", json={"data": await code_for(1)})
        assert (await c.post("/api/sub/1/devices", json={})).status_code == 404
        await c.post("/api/login", json={"data": await code_for(u.id)})
        assert (await c.post("/api/sub/1/devices", json={})).json() == [
            {"id": 7, "name": "Linux"}
        ]


async def test_concurrent_order(monkeypatch):
    import asyncio

    async with db.begin() as d:
        u = await setup(d, monkeypatch)

    async def make():
        async with db.begin() as d:
            return (await checkout(d, u.id, 1, "stars", "mini"))["ref"]

    a, b = await asyncio.gather(make(), make())
    assert a == b
    async with db.begin() as d:
        assert await count(d, orders) == 1


async def test_price_review(monkeypatch):
    async with db.begin() as d:
        u = await setup(d, monkeypatch)
        preview = await checkout(d, u.id, 1, "stars", "mini", preview=True)
        token = preview["quote"]
        await edit(d, tariffs, 1, prices={"stars": 120})
        for bad in [token, "", token + "a"]:
            with pytest.raises(HTTPException) as exc:
                await checkout(d, u.id, 1, "stars", "mini", quote=bad)
            assert exc.value.status_code == 409
        assert not await count(d, orders)
        await edit(d, tariffs, 1, prices={"stars": 100})
        monkeypatch.setattr("backend.sales.now", lambda: int(token.split(".")[0]) + 1)
        with pytest.raises(HTTPException):
            await checkout(d, u.id, 1, "stars", "mini", quote=token)


async def test_bot_quote_and_replay(monkeypatch):
    async with db.begin() as d:
        u = await setup(d, monkeypatch)
        _, _, buttons = await page(d, u, "plan:1")
        key = buttons[0][0].callback_data
        assert len(key.encode()) <= 64
        await page(d, u, key)
        o = await one(d, orders)
        await stars(d, u.tg, o.ref, 100, "XTR", "confirmed")
        await page(d, u, key)
        assert await count(d, orders) == 1


async def test_session_control():
    async with db.begin() as d:
        a = await register(d, 1, "A")
        b = await register(d, 2, "B")
    async with client() as c, client() as second, client() as other:
        for browser, uid in [(c, a.id), (second, a.id), (other, b.id)]:
            assert (
                await browser.post("/api/login", json={"data": await code_for(uid)})
            ).status_code == 200
        own = (await c.get("/api/sessions")).json()
        assert (
            len(own) == 2
            and sum(x["current"] for x in own) == 1
            and "digest" not in own[0]
        )
        external = (await other.get("/api/sessions")).json()[0]["id"]
        assert (await c.post(f"/api/sessions/revoke?sid={external}")).json()[
            "revoked"
        ] == 0
        assert (await c.post("/api/sessions/revoke")).json()["revoked"] == 1
        for browser, expected in [(c, 200), (second, 401), (other, 200)]:
            assert (await browser.get("/api/me")).status_code == expected


async def test_large_queue(monkeypatch):
    from sqlalchemy import insert

    async with db.begin() as d:
        u = await setup(d, monkeypatch)
        await d.execute(
            insert(orders),
            [
                dict(
                    uid=u.id,
                    tid=1,
                    created=now(),
                    ref=str(i),
                    method="lave",
                    currency="RUB",
                    status="pending",
                    expires=now() + 1800,
                )
                for i in range(301)
            ],
        )
    await schedule()
    async with db.begin() as d:
        from sqlalchemy import update

        assert await count(d, jobs, jobs.c.kind == "check") == 300
        await d.execute(update(jobs).values(done=True))
    await schedule()
    async with db.begin() as d:
        assert await count(d, jobs, jobs.c.kind == "check", jobs.c.target == 301) == 1


async def backup_owner(monkeypatch, recipient):
    import pyotp
    from fastapi import Response

    from backend.auth import session

    key = pyotp.random_base32()
    monkeypatch.setenv("ADMIN_IDS", "100")
    monkeypatch.setenv("BACKUP_OWNER_ID", "100")
    monkeypatch.setenv("BACKUP_AGE_RECIPIENT", recipient)
    async with db.begin() as d:
        u = await register(d, 100, "Owner")
        rid = await add(d, roles, role="owner")
        await add(d, admins, uid=u.id, role_id=rid, password="unused", otp=seal(key))
        response = Response()
        await session(d, response, u.id, "admin")
    return response.headers["set-cookie"].split(";")[0], pyotp.TOTP(key).now()


async def test_backup_restrictions(monkeypatch):
    from backend.backup import KIND, export_once

    cookie, otp = await backup_owner(monkeypatch, "age1" + "q" * 58)
    async with client("admin") as c:
        c.headers["cookie"] = cookie
        assert (
            await c.post("/api/admin/backup", json={"otp": otp, "chat_id": 123})
        ).status_code == 422
        monkeypatch.setenv("BACKUP_OWNER_ID", "101")
        assert (await c.post("/api/admin/backup", json={"otp": otp})).status_code == 403
        monkeypatch.setenv("BACKUP_OWNER_ID", "100")
        wrong = str((int(otp) + 1) % 1000000).zfill(6)
        assert (
            await c.post("/api/admin/backup", json={"otp": wrong})
        ).status_code == 403
        assert (await c.post("/api/admin/backup", json={"otp": otp})).status_code == 200
        assert (await c.post("/api/admin/backup", json={"otp": otp})).status_code in (
            409,
            429,
        )
    monkeypatch.setenv("BACKUP_OWNER_ID", "101")
    bot = AsyncMock()
    await export_once(bot)
    bot.send_document.assert_not_called()
    async with db.begin() as d:
        assert (await one(d, jobs, jobs.c.kind == KIND)).error == "failed"


async def test_backup_roundtrip(monkeypatch, tmp_path):
    import shutil
    import subprocess

    from backend.backup import export_once

    if not all(shutil.which(x) for x in ["age-keygen", "pg_dump", "age", "pg_restore"]):
        pytest.skip("install age and PostgreSQL client 17")
    private = tmp_path / "private"
    subprocess.run(["age-keygen", "-o", str(private)], check=True, capture_output=True)
    recipient = subprocess.check_output(
        ["age-keygen", "-y", str(private)], text=True
    ).strip()
    cookie, otp = await backup_owner(monkeypatch, recipient)
    async with client("admin") as c:
        c.headers["cookie"] = cookie
        assert (await c.post("/api/admin/backup", json={"otp": otp})).status_code == 200
    bot = AsyncMock()
    monkeypatch.setattr("backend.backup.CHUNK", 25000)
    await export_once(bot)
    await export_once(bot)
    calls = bot.send_document.await_args_list
    assert len(calls) > 1
    assert all(x.kwargs["chat_id"] == 100 for x in calls)
    encrypted = b"".join(x.kwargs["document"].data for x in calls)
    assert encrypted.startswith(b"age-encryption.org/v1")
    raw = subprocess.check_output(["age", "-d", "-i", str(private)], input=encrypted)
    manifest = subprocess.check_output(["pg_restore", "-l"], input=raw).decode()
    assert (
        "TABLE DATA public users" in manifest
        and "TABLE DATA public payments" in manifest
    )
    async with db.begin() as d:
        assert await count(d, audit, audit.c.action == "backup_sent") == 1


async def test_sbp_wallet(monkeypatch):
    from backend.wallet import balance, request_topup, review

    monkeypatch.setenv("SBP_INSTRUCTIONS", "Банк")
    async with db.begin() as d:
        u = await setup(d, monkeypatch)
        await add(d, providers, name="wallet", enabled=True)
        await edit(d, tariffs, 1, prices={"wallet": 8000})
        i = await request_topup(d, u.id, 10000)
        assert await balance(d, u.id) == 0
        with pytest.raises(HTTPException):
            await request_topup(d, u.id, 10000)
        with pytest.raises(HTTPException):
            await review(d, u.id, i, True, "BANK-10", "")
        await review(d, 1, i, True, "BANK-10", "")
        with pytest.raises(HTTPException):
            await review(d, 1, i, True, "BANK-10", "")
        second = await request_topup(d, u.id, 10000)
        with pytest.raises(HTTPException):
            await review(d, 1, second, True, "bank-10", "")
        await review(d, 1, second, False, "", "Отклонено")
        assert await balance(d, u.id) == 10000
        with pytest.raises(HTTPException):
            await checkout(d, u.id, 1, "wallet", "mini")
        result = await checkout(d, u.id, 1, "wallet", "site")
        assert (await one(d, orders, orders.c.ref == result["ref"])).status == "paid"
        assert await balance(d, u.id) == 2000
        assert await count(d, jobs, jobs.c.kind == "issue") == 1
        with pytest.raises(HTTPException):
            async with d.begin_nested():
                await checkout(d, u.id, 1, "wallet", "site")
        assert await count(d, orders) == 1


async def test_cbr():
    from backend.wallet import display, parse_rate

    fx = parse_rate(
        b'<ValCurs Date="10.12.2026"><Valute><CharCode>USD</CharCode><Value>832,1230</Value><Nominal>10</Nominal></Valute></ValCurs>'
    )
    assert fx["date"] == "2026-12-10" and fx["rate"] == "83.2123"
    assert display(100, fx) == "1.00 ₽ (≈ 0.01 $)"
    assert display(150, None) == "1.50 ₽"


@pytest.mark.parametrize("kind", ["xrocket", "lave"])
async def test_invoices(kind, monkeypatch):
    from backend.integrations.payments import adapters

    x = kind == "xrocket"
    monkeypatch.setenv(
        "XROCKET_WEBHOOK_SECRET" if x else "LAVE_WEBHOOK_SECRET", "secret"
    )
    async with db.begin() as d:
        u = await setup(d, monkeypatch)
        i = await add(
            d,
            orders,
            ref="payment-test",
            uid=u.id,
            tid=1,
            method=kind,
            currency="USDT" if x else "USD",
            amount=12340000 if x else 1234,
            status="pending",
            provider_id="inv_1",
        )
        o = await one(d, orders, orders.c.id == i)
    payload = dict(id="inv_1", status="active")
    if x:
        payload.update(
            priceAmount="12.34",
            priceCurrency="USDT",
            clientInvoiceId=o.ref,
            links={"telegramBotLink": "https://example.invalid/pay"},
        )
    else:
        payload.update(
            face_amount="12.34",
            currency="USD",
            order_id=o.ref,
            pay_url="https://example.invalid/pay",
            fee="0.10",
        )
    adapter = adapters[kind]
    mock = AsyncMock(return_value=payload)
    monkeypatch.setattr(adapter, "request", mock)
    assert await adapter.create(o) == ("inv_1", "https://example.invalid/pay")
    assert mock.call_args.args[1]["clientInvoiceId" if x else "order_id"] == o.ref
    raw = json.dumps(
        {
            "type": "invoice",
            "data": {"event": "invoice_status_changed", "invoice": {"id": "inv_1"}},
        }
        if x
        else {"type": "invoice.paid", "data": {"id": "inv_1"}}
    ).encode()
    ts = str(now() * (1000 if x else 1))
    sig = hmac.new(b"secret", ts.encode() + b"." + raw, "sha256").hexdigest()
    headers = (
        {"signature-version": "v1", "signature-timestamp": ts, "signature": sig}
        if x
        else {"X-LavePay-Timestamp": ts, "X-LavePay-Signature": "v1=" + sig}
    )
    async with client() as c:

        async def send(body=raw):
            return (
                await c.post("/api/hooks/" + kind, content=body, headers=headers)
            ).status_code

        assert await send(raw + b" ") == 401
        assert await send() == 200
        async with db.begin() as d:
            assert await count(d, payments) == 0
        payload["status"] = "paid"
        field = "priceAmount" if x else "face_amount"
        payload[field] = "1"
        assert await send() == 409
        payload[field] = "12.34"
        assert await send() == 200 and await send() == 200
        async with db.begin() as d:
            assert (
                await count(d, payments) == 1
                and await count(d, jobs, jobs.c.kind == "issue") == 1
            )


async def test_wallet_api(monkeypatch):
    from fastapi import Response

    from backend.auth import session

    monkeypatch.setenv("SBP_INSTRUCTIONS", "Банк")
    async with db.begin() as d:
        u = await setup(d, monkeypatch)
        rid = await add(d, roles, role="owner")
        await add(d, admins, uid=1, role_id=rid, password="x", otp="x")
        response = Response()
        await session(d, response, 1, "admin")
    async with client() as c, client("admin") as a, client("mini") as m:
        a.headers["cookie"] = response.headers["set-cookie"].split(";")[0]
        assert (
            await c.post("/api/login", json={"data": await code_for(u.id)})
        ).status_code == 200
        assert (await m.post("/api/login", json={"data": signed()})).status_code == 200
        assert (await m.post("/api/topups", json={"amount": 100})).status_code == 403
        assert (await c.post("/api/topups", json={"amount": 1.5})).status_code == 422
        assert (await c.get("/api/me")).json()["sbp"] == ""
        i = (await c.post("/api/topups", json={"amount": 12345})).json()["id"]
        data = {"id": i, "data": {"bank_ref": "test-1000"}}
        assert (
            await c.post("/api/admin/action/approve_sbp", json=data)
        ).status_code == 403
        assert (
            await a.post("/api/admin/action/approve_sbp", json=data)
        ).status_code == 200
        assert (
            await a.post("/api/admin/action/approve_sbp", json=data)
        ).status_code == 409
        assert (await c.get("/api/me")).json()["wallet"]["kopecks"] == 12345


async def test_installer(tmp_path, monkeypatch):
    import secrets
    from pathlib import Path
    from shutil import copyfile

    from scripts.configure import configure

    copyfile(".env.example", tmp_path / ".env.example")
    monkeypatch.chdir(tmp_path)
    answers = iter(
        ["test.invalid", "test@example.invalid", "test_bot", "123456", "СБП банк", ""]
    )
    monkeypatch.setattr("builtins.input", lambda _: next(answers))
    confidential = iter(["12345:" + secrets.token_hex(18), "", "", "", "", ""])
    monkeypatch.setattr("getpass.getpass", lambda _: next(confidential))
    configure()
    output = Path(".env")
    old = output.read_bytes()
    assert output.stat().st_mode & 0o777 == 0o600
    assert "DOMAIN=test.invalid" in old.decode()
    configure()
    assert output.read_bytes() == old


async def test_silver_pack(monkeypatch):
    from types import SimpleNamespace

    from aiogram.exceptions import TelegramBadRequest

    from bot import icons
    from bot.main import menu, publish_icons

    monkeypatch.setattr(icons, "ids", {})
    monkeypatch.setenv("ADMIN_IDS", "42")
    bot = AsyncMock()
    bot.me.return_value = SimpleNamespace(username="TestBot")
    m = SimpleNamespace(
        chat=SimpleNamespace(type="private"),
        from_user=SimpleNamespace(id=1),
        bot=bot,
        answer=AsyncMock(),
    )
    await publish_icons(m)
    bot.me.assert_not_called()
    pack = SimpleNamespace(
        stickers=[
            SimpleNamespace(emoji=s, custom_emoji_id=str(i + 1))
            for i, s in enumerate(icons.symbols.values())
        ][::-1]
    )
    bot.get_sticker_set.side_effect = [
        TelegramBadRequest(method=None, message="Bad Request: STICKERSET_INVALID"),
        pack,
        pack,
    ]
    m.from_user.id = 42
    await publish_icons(m)
    args = bot.create_new_sticker_set.call_args.kwargs
    assert args["sticker_type"] == "custom_emoji" and len(args["stickers"]) == 22
    assert all(
        f.read_bytes()[16:24] == bytes.fromhex("0000006400000064") for f in icons.files
    )
    icons.ids.clear()
    await icons.load_icons(bot)
    bot.create_new_sticker_set.assert_awaited_once()
    rows = icons.decorate(menu())
    assert [len(r) for r in rows] == [1, 1, 1, 2, 2, 2]
    assert rows[0][0].style == "primary" and rows[0][0].icon_custom_emoji_id == "14"
    assert all(b.icon_custom_emoji_id for row in rows for b in row)
    assert icons.decorate(menu(), False)[0][0].text == "👑 Купить VPN"


async def test_emoji_denied(monkeypatch):
    from types import SimpleNamespace

    from aiogram.exceptions import TelegramBadRequest

    from bot import icons
    from bot.main import display

    monkeypatch.setattr(icons, "ids", {"crown": "123"})
    m = SimpleNamespace(
        bot=SimpleNamespace(id=42),
        answer_photo=AsyncMock(
            side_effect=[TelegramBadRequest(method=None, message="invalid emoji"), None]
        ),
    )
    await display(
        m, SimpleNamespace(id=777, first_name="Joe", username=None), "start", False
    )
    first, second = m.answer_photo.call_args_list
    assert (
        first.kwargs["reply_markup"].inline_keyboard[0][0].icon_custom_emoji_id == "123"
    )
    assert (
        second.kwargs["reply_markup"].inline_keyboard[0][0].icon_custom_emoji_id is None
    )
    assert "0.00 ₽" in second.kwargs["caption"]


async def test_inner_buttons_and_text(monkeypatch):
    from backend.assets import images
    from bot import icons
    from bot.main import B

    monkeypatch.setattr(
        icons, "ids", {k: str(i + 1) for i, k in enumerate(icons.symbols)}
    )
    assert images["settings"] == "24_settings.png"
    async with db.begin() as d:
        u = await setup(d, monkeypatch)
        await edit(d, tariffs, 1, description="<test> & description")
        for key in [
            "menu",
            "profile",
            "buy",
            "plan:1",
            "subscriptions",
            "settings",
            "help",
            "paysupport",
            "balance",
            "news",
            "referral",
            "support",
            "connect",
            "promo",
        ]:
            section, caption, rows = await page(d, u, key)
            assert section in images and "<tg-emoji" in caption and "<b>" in caption
            assert all(
                b.icon_custom_emoji_id for row in icons.decorate(rows) for b in row
            )
            if key == "plan:1":
                assert "&lt;test&gt; &amp;" in caption
                assert rows[-2][0].callback_data == "term:30"
        await cache.set("promo:" + str(u.id), "invalid", ex=30)
        section, caption, rows = await page(d, u, "plan:1")
        assert section == "promo" and "не подходит" in caption
        assert (await page(d, u, rows[0][0].callback_data))[0] == "plans"
        await cache.delete("input:" + str(u.id))
    for label in ["Подключиться", "Оплатить 50 ⭐", "Канал", "Анонс"]:
        b = B(text=label, url="https://example.com")
        assert icons.decorate([[b]])[0][0].icon_custom_emoji_id


async def test_screen_artwork():
    from backend.assets import banners, images, valid

    for key, prefix in dict(
        support="22",
        membership="59",
        settings="24",
        promo="21",
        server="19",
        profile="profile",
        home="home",
    ).items():
        assert images[key].startswith(prefix) and images[key] in banners
        assert not valid(key, "42_support.png")
    assert images["icon_support"] == "42_support.png"


@pytest.mark.parametrize("accepted", [True, False])
async def test_icon_probe(monkeypatch, accepted):
    from types import SimpleNamespace

    from aiogram.types import Message

    from bot import icons
    from bot.main import msg

    monkeypatch.setenv("ADMIN_IDS", "42")
    monkeypatch.setattr(icons, "ids", {})
    bot = AsyncMock()
    bot.id = 888
    bot.me.return_value = SimpleNamespace(username="TestBot")
    bot.get_sticker_set.return_value = SimpleNamespace(
        stickers=[SimpleNamespace(emoji="🏠", custom_emoji_id="999")]
    )
    probe = Message.model_validate(
        dict(
            message_id=3,
            date=1,
            chat=dict(id=42, type="private"),
            reply_markup={
                "inline_keyboard": [
                    [
                        dict(
                            text="Главное меню",
                            callback_data="menu",
                            icon_custom_emoji_id="999" if accepted else None,
                        )
                    ]
                ]
            },
        )
    )
    m = SimpleNamespace(
        chat=probe.chat,
        from_user=SimpleNamespace(id=42),
        bot=bot,
        answer=AsyncMock(side_effect=[probe, None]),
        text="/start",
    )
    monkeypatch.setattr("bot.main.route", AsyncMock())
    await msg(m)
    assert ("без ID" in m.answer.call_args.args[0]) is not accepted
    assert json.loads(await cache.get("icons:888")) == {"home": "999"}


async def test_catalog_cli(monkeypatch):
    from scripts.tariffs import setup as configure

    monkeypatch.setenv("ADMIN_IDS", "42")
    async with db.begin() as d:
        u = await register(d, 42, "Admin")
    paid = dict(
        plan_uuid="p",
        name="Стандарт",
        days=30,
        devices=2,
        price_minor=87,
        managed_devices_available=True,
    )
    trial = dict(plan_uuid="t", days=1, devices=1, available=True)
    monkeypatch.setattr(
        hexapi, "plans", AsyncMock(return_value=dict(plans=[paid], trial=trial))
    )
    first = iter(["да", "100", ""])
    await configure(lambda _: next(first))
    async with db.begin() as d:
        assert await count(d, tariffs) == 2 and not await count(
            d, tariffs, tariffs.c.enabled
        )
        assert not await count(d, providers)
    second = iter(["да", "0", "100", "да"])
    await configure(lambda _: next(second))
    await configure(lambda _: pytest.fail("Unexpected price prompt"))
    async with db.begin() as d:
        assert await count(d, tariffs, tariffs.c.enabled) == 2
        assert (await one(d, tariffs, tariffs.c.plan == "p")).prices == {"stars": 100}
        assert (await one(d, providers, providers.c.name == "stars")).enabled
        assert not await count(d, subs)
        assert (
            len(
                [
                    b
                    for r in (await page(d, u, "buy"))[2]
                    for b in r
                    if (b.callback_data or "").startswith(("plan:", "terms"))
                ]
            )
            == 2
        )


async def test_auto_stars_markup(monkeypatch):
    from scripts.tariffs import setup as configure
    from scripts.tariffs import stars_price

    assert stars_price(87, 30) == 87
    assert stars_price(1385, 30) == 1385
    assert stars_price(87, 31) == 88
    monkeypatch.setenv("ADMIN_IDS", "42")
    async with db.begin() as d:
        await register(d, 42, "Owner")
    paid = dict(
        plan_uuid="p",
        name="Стандарт",
        days=30,
        devices=2,
        price_minor=87,
        managed_devices_available=True,
    )
    trial = dict(plan_uuid="t", days=1, devices=1, available=True)
    monkeypatch.setattr(
        hexapi, "plans", AsyncMock(return_value=dict(plans=[paid], trial=trial))
    )
    await configure(markup=30)
    async with db.begin() as d:
        t = await one(d, tariffs, tariffs.c.plan == "p")
        assert t.enabled and t.prices == {"stars": 87}
        assert not (await one(d, tariffs, tariffs.c.trial)).enabled
        await edit(d, tariffs, t.id, prices={"wallet": 12000, "stars": 88})
    await configure(markup=30)
    async with db.begin() as d:
        assert (await one(d, tariffs, tariffs.c.plan == "p")).prices == {
            "wallet": 12000,
            "stars": 87,
        }
        assert await count(d, providers, providers.c.enabled) == 1
        assert not await count(d, orders)


@pytest.mark.parametrize("failure", ["lost", "slow", "busy"])
async def test_supplier_recover(monkeypatch, failure):
    from types import SimpleNamespace

    from backend.integrations.hexpartners import purchase

    monkeypatch.setenv("VPN_API_KEY", "fake_live")
    monkeypatch.setenv("VPN_BOT_ID", str(uuid4()))
    snap = dict(trial=False, plan="plan")
    request = purchase("ref", 2, 87, snap, 42)
    assert request["body"]["managed_devices"] and request["body"]["telegram_id"] == 42
    snap["vpn_request"] = request
    o = SimpleNamespace(snapshot=snap, ref="ref")
    sent = []

    def handler(r):
        assert r.headers["authorization"] == "Bearer fake_live"
        if r.method == "GET":
            if not sent:
                return httpx.Response(404, json={"error_code": "operation_not_found"})
            return httpx.Response(
                200,
                json={
                    "operation": {
                        "status": "done",
                        "custom_id": "ref",
                        "result": {
                            "custom_id": "ref",
                            "charged_minor": 87,
                            "balance_after_minor": 101,
                            "subscription": {"subscription_id": "s"},
                        },
                    }
                },
            )
        sent.append(json.loads(r.content))
        if failure == "slow":
            raise httpx.ReadTimeout("timeout")
        if failure == "busy":
            return httpx.Response(409, json={"error_code": "operation_in_progress"})
        return httpx.Response(503, json={"error_code": "upstream_unavailable"})

    c = HexPartnersClient(httpx.MockTransport(handler))
    for _ in range(2):
        result = await c.issue(o)
        assert result["_charge"] == 87 and result["subscription_id"] == "s"
    assert sent == [request["body"]]
    monkeypatch.setenv("VPN_API_KEY", "sb_fake")
    assert "managed_devices" not in purchase("new", 2, 87, snap)["body"]
    with pytest.raises(ProviderError, match="environment_mismatch"):
        await c.issue(o)


async def test_unknown_and_rate_limit(monkeypatch):
    def unknown(r):
        assert r.method == "GET"
        return httpx.Response(
            200, json={"operation": {"custom_id": "ref", "status": "unknown"}}
        )

    with pytest.raises(ProviderError, match="operation_unknown"):
        await HexPartnersClient(httpx.MockTransport(unknown)).money(
            "subscriptions", {"custom_id": "ref"}
        )
    sleep = AsyncMock()
    monkeypatch.setattr("backend.integrations.hexpartners.asyncio.sleep", sleep)
    answers = iter(
        [
            httpx.Response(429, headers={"Retry-After": "2"}),
            httpx.Response(200, json={"spendable_minor": 500}),
            httpx.Response(
                403, json={"error_code": "key_read_only", "error": "PRIVATE"}
            ),
        ]
    )
    c = HexPartnersClient(httpx.MockTransport(lambda r: next(answers)))
    assert (await c.balance())["spendable_minor"] == 500
    sleep.assert_awaited_once_with(2)
    with pytest.raises(ProviderError, match="key_read_only") as ex:
        await c.balance()
    assert "PRIVATE" not in ex.value.public


async def test_rate_limit_shared_cooldown_does_not_shorten(monkeypatch):
    key = "test_shared_cooldown"
    monkeypatch.setenv("VPN_API_KEY", key)
    prefix = "hex:" + hashlib.sha256(key.encode()).hexdigest()[:16] + ":"
    actual_client = httpx.AsyncClient
    calls = []

    async def handler(req):
        calls.append(req.url.path)
        # Another worker has received a longer cooldown while our request was in flight.
        await cache.set(prefix + "pause", "1", ex=20)
        return httpx.Response(429, headers={"Retry-After": "3"})

    def mock_client(*args, **kwargs):
        kwargs["transport"] = httpx.MockTransport(handler)
        return actual_client(*args, **kwargs)

    monkeypatch.setattr(
        "backend.integrations.hexpartners.httpx.AsyncClient", mock_client
    )
    try:
        with pytest.raises(ProviderError, match="rate_limited") as first:
            await HexPartnersClient().balance()
        assert 10 <= first.value.delay <= 20
        with pytest.raises(ProviderError, match="rate_limited") as second:
            await HexPartnersClient().balance()
        assert 10 <= second.value.delay <= 20
        assert calls == ["/api/v1/vpn/balance"]
    finally:
        await cache.delete(prefix + "rate", prefix + "pause")


async def test_restore_and_transition(monkeypatch):
    from backend.sales import restore_subscriptions

    v = dict(
        subscription_id="mine",
        telegram_id=2,
        external_user_id=None,
        plan_uuid="plan",
        status="active",
        end_date="2032-01-01T00:00:00Z",
        devices=2,
        device_enrollment="transition_pending",
        subscription_url="https://example.invalid/sub",
    )
    monkeypatch.setattr(
        hexapi,
        "by_telegram",
        AsyncMock(
            return_value=dict(
                items=[v, dict(v, subscription_id="other", telegram_id=3)], total=2
            )
        ),
    )
    monkeypatch.setattr(hexapi, "info", AsyncMock(return_value=v))
    async with db.begin() as d:
        u = await setup(d, monkeypatch)
        assert await restore_subscriptions(d, u) == dict(
            imported=1, skipped=1, more=False
        )
        s = await one(d, subs)
        assert s.transition and reveal(s.link) == v["subscription_url"]
        _, caption, rows = await page(d, u, "sub:1")
        assert "переход" in caption and not any(
            b.url or b.copy_text for r in rows for b in r
        )
        with pytest.raises(ProviderError, match="unsupported_for_product"):
            await checkout(d, u.id, 1, "stars", "mini", renew=s.id)


async def test_deposit_before_sale(monkeypatch):
    async with db.begin() as d:
        u = await setup(d, monkeypatch)
        monkeypatch.setattr(
            hexapi, "balance", AsyncMock(return_value={"spendable_minor": 99})
        )
        with pytest.raises(ProviderError, match="insufficient_balance"):
            await checkout(d, u.id, 1, "stars", "mini")
        assert not await count(d, orders)


@pytest.mark.parametrize(
    ("hours", "event_type", "remote_status", "expected"),
    [
        (47, "subscription.expires_in_48h", "active", "48"),
        (-48, "subscription.expired", "expired", "истёк"),
        (72, "subscription.expired", "active", "72"),
    ],
)
async def test_webhook_reminder(
    monkeypatch, hours, event_type, remote_status, expected
):
    monkeypatch.setenv("HEXPARTNERS_WEBHOOK_SECRET", "sample")
    monkeypatch.setenv("VPN_API_KEY", "test_only")
    end = now() + hours * 3600
    from datetime import UTC, datetime

    async with db.begin() as d:
        u = await setup(d, monkeypatch)
        i = await add(d, subs, uid=u.id, tid=1, remote="s", status="active", end=end)
        await edit(d, subs, i, created=now() - 7 * 86400)
    monkeypatch.setattr(
        hexapi,
        "info",
        AsyncMock(
            return_value=dict(
                subscription_id="s",
                status=remote_status,
                end_date=datetime.fromtimestamp(end, UTC).isoformat(),
                devices=2,
            )
        ),
    )
    async with client() as c:

        async def send(sandbox, valid):
            raw = json.dumps(
                dict(
                    event_id="evt",
                    event=event_type,
                    sandbox=sandbox,
                    subscription=dict(subscription_id="s"),
                )
            ).encode()
            ts = str(now())
            sig = hmac.new(
                b"sample" if valid else b"wrong", ts.encode() + b"." + raw, "sha256"
            ).hexdigest()
            return (
                await c.post(
                    "/api/hooks/hex",
                    headers={
                        "X-Webhook-Timestamp": ts,
                        "X-Signature-V2": "sha256=" + sig,
                    },
                    content=raw,
                )
            ).status_code

        assert await send(True, True) == 401
        assert await send(False, False) == 401
        assert await send(False, True) == await send(False, True) == 200
    await tick(None)
    await schedule()
    async with db.begin() as d:
        assert await count(d, notes) == 1 and expected in (await one(d, notes)).body
        assert not await count(d, orders)


async def test_sandbox_simulate(monkeypatch):
    def handler(req):
        if req.method == "GET":
            return httpx.Response(404, json={"error_code": "operation_not_found"})
        assert req.headers["x-sandbox-simulate"] == "upstream_unavailable"
        assert "managed_devices" not in json.loads(req.content)
        return httpx.Response(
            503,
            headers={"Retry-After": "17"},
            json={"error_code": "upstream_unavailable"},
        )

    c = HexPartnersClient(httpx.MockTransport(handler))
    with pytest.raises(ProviderError) as e:
        await c.money(
            "subscriptions", dict(custom_id="one"), simulate="upstream_unavailable"
        )
    assert e.value.delay == 17
    monkeypatch.setenv("VPN_API_KEY", "fake_live")
    with pytest.raises(HTTPException):
        await c.advance("s", 700)
    with pytest.raises(HTTPException):
        await c.call("subscriptions", "POST", {}, simulate="slow")


async def test_storefront_lifetime(monkeypatch):
    from bot.storefront import activation
    from scripts.tariffs import setup as publish

    monkeypatch.setenv("ADMIN_IDS", "1")
    monkeypatch.setenv("VPN_API_KEY", "fake_live")
    async with db.begin() as d:
        u = await register(d, 1, "Owner")
    life = dict(
        available=True,
        plan_uuid="forever",
        name="Навсегда",
        devices=15,
        limited_traffic_bytes=75 * 2**30,
        price_minor=999,
    )
    monkeypatch.setattr(
        hexapi, "plans", AsyncMock(return_value=dict(plans=[], lifetime=life))
    )
    monkeypatch.setattr(
        hexapi, "balance", AsyncMock(return_value=dict(spendable_minor=2000))
    )
    await publish(markup=30)
    life["price_minor"] = 1001
    await publish(markup=30)
    async with db.begin() as d:
        _, text, rows = await page(d, u, "buy")
        assert "Навсегда" in text and rows[0][0].callback_data == "term:0"
        _, text, rows = await page(d, u, "term:0")
        assert "75 ГБ" in text and "1001 ⭐" in text
        _, text, rows = await page(d, u, rows[0][0].callback_data)
        assert "Навсегда" in text
        await page(d, u, rows[0][0].callback_data)
        o = await one(d, orders)
        assert (
            o.amount == 1001
            and o.snapshot["vpn_request"]["body"]["max_charge_minor"] == 1001
        )
        assert "managed_devices" not in o.snapshot["vpn_request"]["body"]
        await add(
            d,
            subs,
            uid=u.id,
            tid=o.tid,
            remote="forever",
            status="active",
            end=4102444800,
            devices=15,
            link=seal("https://example.invalid/s"),
        )
        s = await one(d, subs)
        text, buttons = activation(s, await one(d, tariffs), False)
        assert "2100" not in text and buttons[0][0].url
        _, text, rows = await page(d, u, "sub:1")
        assert "2100" not in text and not any(
            b.text == "Продлить" for row in rows for b in row
        )
        with pytest.raises(HTTPException):
            await checkout(d, u.id, o.tid, "stars", "mini", renew=s.id)


async def test_storefront_term(monkeypatch):
    async with db.begin() as d:
        u = await setup(d, monkeypatch)
        await add(
            d,
            tariffs,
            name="Премиум",
            plan="p2",
            days=30,
            devices=15,
            traffic=30 * 2**30,
            prices={"stars": 200},
            discount=10,
            enabled=True,
        )
        _, _, buttons = await page(d, u, "buy")
        assert buttons[0][0].callback_data == "terms"
        _, _, buttons = await page(d, u, "terms")
        _, body, buttons = await page(d, u, buttons[0][0].callback_data)
        assert "30 ГБ" in body and "180 ⭐" in body
        assert (
            buttons[1][0].style == "primary" and buttons[-2][0].callback_data == "terms"
        )


async def test_trial_card(monkeypatch):
    from types import SimpleNamespace

    from aiogram import Bot

    check = AsyncMock(return_value=SimpleNamespace(status="member"))
    monkeypatch.setattr(Bot, "get_chat_member", check)
    from sqlalchemy import literal, select

    from backend.api import profile
    from scripts.tariffs import setup as publish

    monkeypatch.setenv("ADMIN_IDS", "42")
    async with db.begin() as d:
        u = await register(d, 42, "Owner")
    trial = dict(
        available=True, plan_uuid="trial", days=3, devices=1, traffic_limit_bytes=2**30
    )
    monkeypatch.setattr(
        hexapi, "plans", AsyncMock(return_value=dict(plans=[], trial=trial))
    )
    await publish(markup=30, include_trial=True)
    async with db.begin() as d:
        u = (
            (
                await d.execute(
                    select(users, literal("mini").label("channel")).where(
                        users.c.id == u.id
                    )
                )
            )
            .mappings()
            .one()
        )
        _, text, buttons = await page(d, u, "buy")
        assert "Пробный доступ" in text
        assert (await profile(d, u))["used_trials"] == []
        await cache.set("promo:" + str(u.id), "SAVED", ex=60)
        _, _, preview = await page(d, u, buttons[0][0].callback_data)
        await page(d, u, preview[0][0].callback_data)
        o = await one(d, orders)
        assert not o.amount
        assert (await profile(d, u))["used_trials"] == [o.tid]
        assert await cache.get("promo:" + str(u.id)) == "SAVED"
        monkeypatch.setattr(
            hexapi,
            "issue",
            AsyncMock(
                return_value=dict(
                    subscription_id="s",
                    status="active",
                    end_date="2032-01-01T00:00:00Z",
                    devices=1,
                    subscription_url="https://example.invalid/s",
                )
            ),
        )
        await fulfill(d, o)
        assert (await profile(d, u))["subscriptions"][0]["traffic"] == 2**30
        section, caption, rows = await page(d, u, "order:" + o.ref)
        assert (
            section == "active"
            and "Пробный период активирован" in caption
            and "1 ГБ" in caption
        )
        assert rows[0][0].url and rows[2][0].web_app
        assert "Пробный доступ" not in (await page(d, u, "buy"))[1]


async def test_mini_links_keep_silver_icons_and_catalog(monkeypatch):
    from bot import icons

    monkeypatch.setattr(icons, "ids", {"layers": "120", "devices": "121"})
    async with db.begin() as d:
        u = await setup(d, monkeypatch)
        await edit(d, tariffs, 1, name="Про <test> &", days=90)
        _, caption, rows = await page(d, u, "term:90")
        assert "3 месяца" in caption and "<b>Про &lt;test&gt; &amp;</b>" in caption
        button = next(b for row in icons.decorate(rows) for b in row if b.web_app)
        assert button.web_app.url.endswith("?page=plans&days=90")
        assert button.icon_custom_emoji_id == "120"
        assert rows[0][0].callback_data == "plan:1"
        assert rows[0][0].text.endswith("устр.")
        await add(
            d,
            subs,
            uid=u.id,
            tid=1,
            remote="sub",
            status="active",
            end=now() + 3600,
            devices=2,
        )
        _, _, rows = await page(d, u, "sub:1")
        button = next(b for row in icons.decorate(rows) for b in row if b.web_app)
        assert button.web_app.url.endswith("?page=connect&sid=1")
        assert button.icon_custom_emoji_id == "121"


async def test_bot_category_catalog_and_return(monkeypatch):
    from bot import icons

    monkeypatch.setattr(icons, "ids", {"layers": "111", "bolt": "222", "crown": "333"})
    async with db.begin() as d:
        u = await setup(d, monkeypatch)
        await edit(d, tariffs, 1, name="Стандарт")
        for i, (name, devices, days, points) in enumerate(
            [
                ("Стандарт", 2, 90, 200),
                ("Про", 5, 30, 110),
                ("Премиум", 15, 30, 180),
                ("Отдельный", 3, 14, 40),
                ("Навсегда", 15, 0, 500),
            ]
        ):
            await add(
                d,
                tariffs,
                name=name,
                plan=str(i),
                days=days,
                devices=devices,
                prices={"stars": points},
                enabled=True,
                traffic=10 * 2**30,
            )
        await add(
            d,
            tariffs,
            name="Для сайта",
            plan="external",
            days=7,
            devices=2,
            prices={"lave": 140},
            enabled=True,
        )
        _, _, rows = await page(d, u, "buy")
        assert [b.callback_data for b in rows[0]] == ["terms", "term:0"]
        choices = [
            b
            for row in icons.decorate(rows)
            for b in row
            if (b.callback_data or "").startswith("category:")
        ]
        assert len(choices) == 4
        by_name = {b.text.split(" · ")[0]: b for b in choices}
        assert set(by_name) == {"Стандарт", "Про", "Премиум", "Отдельный"}
        assert by_name["Премиум"].icon_custom_emoji_id == "333"
        assert by_name["Про"].icon_custom_emoji_id == "222"
        key = by_name["Стандарт"].callback_data
        _, text, rows = await page(d, u, key)
        assert "Стандарт" in text and "Премиум" not in text and "10 ГБ" in text
        assert rows[0][0].text.startswith("1 месяц") and rows[1][0].text.startswith(
            "3 месяца"
        )
        assert rows[2][0].web_app.url.endswith("plans&category=" + key.split(":")[1])
        assert rows[-2][0].callback_data == "buy"
        _, _, preview = await page(d, u, rows[0][0].callback_data)
        assert preview[-2][0].callback_data == "category:1"
        _, prompt, _ = await page(d, u, preview[1][0].callback_data)
        assert "не подходит" not in prompt
        target = await cache.getdel("input:" + str(u.id))
        assert target == "plan:1:0:category"
        await cache.set("promo:" + str(u.id), "A", ex=30)
        _, text, confirmed = await page(d, u, target)
        assert "80 ⭐" in text and confirmed[-2][0].callback_data == "category:1"
        assert not await count(d, orders)
        await edit(d, tariffs, 1, enabled=False)
        _, _, fallback = await page(d, u, "category:1")
        assert fallback[0][0].callback_data == "terms"


async def test_trial_only_publication_and_new_user(monkeypatch):
    from types import SimpleNamespace

    from aiogram import Bot

    from bot import icons

    check = AsyncMock(return_value=SimpleNamespace(status="left"))
    monkeypatch.setattr(Bot, "get_chat_member", check)
    from scripts.tariffs import setup as publish

    monkeypatch.setenv("ADMIN_IDS", "1")
    async with db.begin() as d:
        await setup(d, monkeypatch)
        fresh = await register(d, 777, "Новый")
        before = dict(await one(d, tariffs, tariffs.c.id == 1))
        assert "недоступен" in (await page(d, fresh, "trial"))[1]
    fixture = dict(
        plans=[
            dict(
                plan_uuid="other",
                days=90,
                devices=5,
                price_minor=320,
                managed_devices_available=True,
            )
        ],
        trial=dict(
            available=True,
            plan_uuid="trial",
            days=3,
            devices=1,
            traffic_limit_bytes=2**30,
        ),
    )
    monkeypatch.setattr(hexapi, "plans", AsyncMock(return_value=fixture))
    await publish(trial_only=True)
    await publish(trial_only=True)
    async with db.begin() as d:
        assert await count(d, tariffs) == 2
        assert dict(await one(d, tariffs, tariffs.c.id == 1)) == before
        _, _, home = await page(d, fresh, "start")
        assert home[1][0].callback_data == "trial" and "3 дн." in home[1][0].text
        _, caption, rows = await page(d, fresh, "trial")
        assert (
            "Бесплатно" in caption
            and "1 ГБ" in caption
            and rows[0][0].text == "Активировать"
        )
        assert not await count(d, orders)
        check.assert_not_awaited()
        key = rows[0][0].callback_data
        section, _, prompt = await page(d, fresh, key)
        assert section == "membership"
        monkeypatch.setattr(icons, "ids", {"check": "123", "card": "456"})
        assert icons.decorate(prompt)[1][0].icon_custom_emoji_id == "123"
        assert icons.decorate(prompt, False)[1][0].text == "✅ Проверить и активировать"
        check.assert_awaited_once_with(
            chat_id="@SbaVPNOfficial", user_id=fresh.tg, request_timeout=5
        )
        assert prompt[0][0].url == "https://t.me/SbaVPNOfficial"
        assert prompt[1][0].callback_data == key
        for channel in ("site", "mini"):
            with pytest.raises(HTTPException) as exc:
                await checkout(d, fresh.id, int(key.split(":")[1]), "free", channel)
            assert exc.value.status_code == 403
        check.side_effect = TimeoutError()
        assert "Не удалось" in (await page(d, fresh, key))[1]
        assert not await count(d, orders)
        check.side_effect = None
        check.return_value = SimpleNamespace(status="administrator")
        await page(d, fresh, prompt[1][0].callback_data)
        _, _, home = await page(d, fresh, "menu")
        assert not any(b.callback_data == "trial" for row in home for b in row)
        assert "уже активировали" in (await page(d, fresh, "trial"))[1]
        assert await count(d, orders) == 1
    fixture["trial"] = {"available": False}
    with pytest.raises(HTTPException):
        await publish(trial_only=True)


async def test_site_payments_setup_and_separation(monkeypatch):
    from backend.sales import catalog
    from backend.site_pricing import SitePricing, payment_status, publish_prices

    async with db.begin() as d:
        u = await setup(d, monkeypatch)
        policy = SitePricing(
            methods=["xrocket", "usdt", "lave"], markup=30, usdt_per_usd="1"
        )
        with pytest.raises(HTTPException):
            await publish_prices(d, u.id, policy, preview=True)
        for k in (
            "XROCKET_TOKEN",
            "XROCKET_WEBHOOK_SECRET",
            "LAVE_API_KEY",
            "LAVE_WEBHOOK_SECRET",
        ):
            monkeypatch.setenv(k, "fixture")
        await add(
            d,
            tariffs,
            name="Доп.",
            plan="custom",
            devices=2,
            days=14,
            cost=87,
            prices={"wallet": 12900, "usdt": 1580000},
            enabled=True,
        )
        await add(
            d,
            tariffs,
            name="Скидка",
            plan="discount",
            devices=2,
            days=14,
            cost=59,
            prices={"stars": 80},
            discount=15,
            enabled=True,
        )
        await add(d, tariffs, name="Скрыт", plan="off", devices=5, days=30, cost=60)
        preview = await publish_prices(d, u.id, policy, preview=True)
        assert preview["updated"] == 2
        assert preview["plans"][0]["new"] == {
            "xrocket": 1300000,
            "lave": 130,
            "usdt": 1300000,
        }
        assert preview["plans"][1]["new"] == {"xrocket": 1140000, "lave": 114}
        assert await count(d, providers) == 1
        with pytest.raises(HTTPException):
            await publish_prices(d, u.id, policy, preview=False)
        policy.quote = preview["quote"]
        await publish_prices(d, u.id, policy, preview=False)
        assert all(
            m["enabled"] and m["plans"] == 2 and not m["missing"]
            for m in await payment_status(d)
        )
        assert (await one(d, tariffs, tariffs.c.id == 2)).prices == dict(
            wallet=12900, usdt=1580000, lave=114, xrocket=1140000
        )
        assert await count(d, providers) == 4
        assert {t["id"]: t["prices"] for t in await catalog(d, "mini")} == {
            1: {"stars": 100},
            2: {},
            3: {"stars": 80},
        }
        assert all("stars" not in t["prices"] for t in await catalog(d, "site"))
        with pytest.raises(HTTPException):
            await checkout(d, u.id, 1, "xrocket", "mini", preview=True)
        for m in policy.methods:
            quote = await checkout(d, u.id, 1, m, "site", preview=True)
            assert quote["amount"] == preview["plans"][0]["new"][m]
        again = await publish_prices(d, u.id, policy, preview=True)
        assert again["updated"] == 0 and again["quote"] != preview["quote"]
        with pytest.raises(HTTPException):
            await publish_prices(d, u.id, policy, preview=False)
        policy.quote = again["quote"]
        await publish_prices(d, u.id, policy, preview=False)
        assert await count(d, providers) == 4
        assert await count(d, orders) == 0


async def test_site_pricing_owner_and_invoice_jobs(monkeypatch):
    from fastapi import Response

    from backend.auth import session
    from backend.integrations.payments import adapters
    from backend.workers.main import work

    for key in (
        "XROCKET_TOKEN",
        "LAVE_API_KEY",
        "LAVE_WEBHOOK_SECRET",
        "XROCKET_WEBHOOK_SECRET",
    ):
        monkeypatch.setenv(key, "fixture-not-for-clients")

    async with db.begin() as d:
        u = await setup(d, monkeypatch)
        cookies = {}
        for uid, role in ((1, "owner"), (2, "support")):
            rid = await add(d, roles, role=role)
            await add(d, admins, uid=uid, role_id=rid, password="x", otp="x")
            response = Response()
            await session(d, response, uid, "admin")
            cookies[role] = response.headers["set-cookie"].split(";")[0]
    params = dict(methods=["xrocket", "usdt", "lave"], markup=30, usdt_per_usd="1")
    url = "/api/admin/site-prices"
    async with client("admin") as admin, client() as site:
        admin.headers["cookie"] = cookies["support"]
        assert (await admin.post(url, json=params)).status_code == 403
        admin.headers["cookie"] = cookies["owner"]
        dashboard = await admin.get("/api/admin/dashboard")
        assert "fixture-not-for-clients" not in dashboard.text
        assert all(not x["enabled"] for x in dashboard.json()["site_payments"])
        params["quote"] = (await admin.post(url, json=params)).json()["quote"]
        assert (
            await admin.post(url + "?preview=false", json=params)
        ).status_code == 200
        assert (
            await site.post("/api/login", json={"data": await code_for(u.id)})
        ).status_code == 200
        assert (await site.get("/api/public")).json()["tariffs"][0]["prices"] == dict(
            xrocket=1300000, lave=130, usdt=1300000
        )
        for method in params["methods"]:
            payload = {"method": method, "tid": 1}
            payload["quote"] = (
                await site.post("/api/order?preview=true", json=payload)
            ).json()["quote"]
            result = (await site.post("/api/order", json=payload)).json()
            ref = result["ref"]
            assert (await site.post("/api/order", json=payload)).json()["ref"] == ref
            link = "https://example.invalid/" + method
            if method == "xrocket":
                invoice = dict(
                    id="xr",
                    clientInvoiceId=ref,
                    priceAmount="1.30",
                    priceCurrency="USDT",
                    links=dict(telegramBotLink=link),
                )
            elif method == "usdt":
                invoice = dict(
                    invoice_id=102,
                    web_app_invoice_url=link,
                    payload=ref,
                    amount="1.30",
                    asset="USDT",
                )
            else:
                invoice = dict(
                    id="lp",
                    pay_url=link,
                    order_id=ref,
                    currency="USD",
                    face_amount="1.30",
                )
            request = AsyncMock(return_value=invoice)
            monkeypatch.setattr(adapters[method], "request", request)
            async with db.begin() as d:
                o = await one(d, orders, orders.c.ref == ref)
                j = await one(d, jobs, jobs.c.kind == "invoice", jobs.c.target == o.id)
                await work(d, j, None)
                await work(d, j, None)
                request.assert_awaited_once()
                if method == "usdt":
                    assert request.call_args.kwargs["amount"] == "1.3"
                    assert request.call_args.kwargs["asset"] == "USDT"
            status = (await site.get("/api/order/" + ref)).json()
            assert status["url"] == link and status["status"] == "pending"
        async with db.begin() as d:
            assert await count(d, orders) == 3
            assert not await count(d, payments)
            assert not await count(d, jobs, jobs.c.kind == "issue")


async def test_sync_provider_changes_across_bot_and_api(monkeypatch):
    from backend.api import manage

    v = dict(
        subscription_id="s",
        subscription_url="https://example.invalid/new",
        status="active",
        plan_uuid="new",
        end_date="2032-01-01T00:00:00Z",
        devices=4,
        traffic_used_bytes=101,
    )
    monkeypatch.setattr(hexapi, "info", AsyncMock(return_value=v))
    async with db.begin() as d:
        u = await setup(d, monkeypatch)
        tid = await add(d, tariffs, plan="new", name="Новый", days=30, devices=4)
        i = await add(d, subs, uid=u.id, tid=1, remote="s", status="expired", end=1)
        _, caption, _ = await page(d, u, f"sync:{i}")
        assert "Новый" in caption and "Активна" in caption
        s = await owned(d, u.id, i)
        assert s.tid == tid and s.used == 101 and s.devices == 4
        assert reveal(s.link) == v["subscription_url"]
        v.update(subscription_id="other", subscription_url=None, status="frozen")
        with pytest.raises(ProviderError, match="invalid_response"):
            await manage(i, "sync", d=d, u=u)
        assert (await owned(d, u.id, i)).link == s.link
        v.update(subscription_id="s")
        await manage(i, "sync", d=d, u=u)
        s = await owned(d, u.id, i)
        assert s.status == "frozen" and not s.link


async def test_sync_recovers_missed_renewal(monkeypatch):
    async with db.begin() as d:
        u = await setup(d, monkeypatch)
        for remote, age in [("recent", 7200), ("stale", 90000)]:
            await add(
                d,
                subs,
                uid=u.id,
                tid=1,
                remote=remote,
                status="expired",
                end=1,
                synced=now() - age,
            )
    await schedule()
    await schedule()
    async with db.begin() as d:
        assert await count(d, jobs, jobs.c.kind == "sync") == 1
        stale = await one(d, subs, subs.c.remote == "stale")
        assert (await one(d, jobs, jobs.c.kind == "sync")).target == stale.id


async def test_gift_claim(monkeypatch):
    import asyncio

    from backend.sales import gift_token, receive_gift

    async with db.begin() as d:
        u = await setup(d, monkeypatch)
        a = await register(d, 3, "A")
        b = await register(d, 4, "B")
        ordinary = await checkout(d, u.id, 1, "stars", "mini")
        _, _, buttons = await page(d, u, "present:1")
        await page(d, u, buttons[0][0].callback_data)
        o = await one(d, orders, orders.c.ref != ordinary["ref"])
        token = gift_token(o)
        with pytest.raises(HTTPException):
            await receive_gift(d, a, token, confirm=True)
        for _ in range(2):
            await stars(d, u.tg, o.ref, 100, "XTR", "gift")
        for who, key in [(u, token), (b, token + "a")]:
            with pytest.raises(HTTPException):
                await receive_gift(d, who, key, confirm=True)
        assert token in (await page(d, u, "order:" + o.ref))[1]
        await page(d, a, "receive:" + token)
        assert not await count(d, jobs, jobs.c.kind == "issue")

    async def accept(user):
        async with db.begin() as d:
            try:
                await page(d, user, "claim:" + token)
                return user.id
            except HTTPException:
                return None

    winners = [i for i in await asyncio.gather(accept(a), accept(b)) if i]
    assert len(winners) == 1
    async with db.begin() as d:
        order = await one(d, orders, orders.c.id == o.id)
        assert (
            order.snapshot["vpn_request"]["body"]["external_user_id"]
            == f"sba-{winners[0]}"
        )
        monkeypatch.setattr(
            hexapi,
            "issue",
            AsyncMock(
                return_value=dict(
                    subscription_id="gift",
                    subscription_url="https://example.invalid/gift",
                    status="active",
                    end_date="2031-02-01T00:00:00Z",
                    devices=2,
                    plan_uuid="plan",
                    is_trial=False,
                )
            ),
        )
        await fulfill(d, order)
        assert (await one(d, subs)).uid == winners[0]
        assert token not in (await page(d, u, "order:" + o.ref))[1]
        assert await count(d, jobs, jobs.c.kind == "issue") == 1


async def test_wallet_gift(monkeypatch):
    from backend.schema import wallet_entries
    from backend.wallet import balance

    async with db.begin() as d:
        u = await setup(d, monkeypatch)
        await add(d, providers, name="wallet", enabled=True)
        await edit(d, tariffs, 1, prices={"wallet": 900})
        await add(d, wallet_entries, uid=u.id, amount=1000, ref="test")
        args = (d, u.id, 1, "wallet", "site")
        preview = await checkout(*args, preview=True, gift=True)
        with pytest.raises(HTTPException):
            await checkout(*args, quote=preview["quote"])
        for _ in range(2):
            await checkout(*args, quote=preview["quote"], gift=True)
        assert await balance(d, u.id) == 100
        assert (await one(d, orders)).status == "gift"


async def test_admin_menu(monkeypatch):
    from backend.admin import resources
    from bot.main import admin_dashboard

    async with db.begin() as d:
        u = await setup(d, monkeypatch)
        assert (await admin_dashboard(d, u.tg))[1] is None
        role = await add(d, roles, role="support")
        await add(d, admins, uid=u.id, role_id=role, password="unused", otp="unused")
        assert len((await admin_dashboard(d, u.tg))[1].inline_keyboard[0]) == 1
        await edit(d, roles, role, role="owner")
        _, markup = await admin_dashboard(d, u.tg)
        from bot import icons

        monkeypatch.setattr(
            icons, "ids", {key: str(i + 1) for i, key in enumerate(icons.symbols)}
        )
        assert len(markup.inline_keyboard) == 12
        for row in icons.decorate(markup.inline_keyboard):
            for button in row:
                assert button.icon_custom_emoji_id
                if button.callback_data:
                    assert button.callback_data in {
                        "report:1",
                        "report:7",
                        "report:30",
                        "report:0",
                    }
                    continue
                assert button.url.split("=")[-1] in {*resources, "backup", "channel"}


async def test_channel_post(monkeypatch):
    from types import SimpleNamespace

    from aiogram import Bot
    from fastapi import Response

    from backend.auth import session

    send = AsyncMock(return_value=SimpleNamespace(message_id=48))
    monkeypatch.setattr(Bot, "send_message", send)
    async with db.begin() as d:
        cookies = {}
        for tg, role in enumerate(("owner", "support"), 1):
            user = await register(d, tg, role)
            rid = await add(d, roles, role=role)
            await add(d, admins, uid=user.id, role_id=rid, password="x", otp="x")
            response = Response()
            await session(d, response, user.id, "admin")
            cookies[role] = response.headers["set-cookie"].split(";")[0]
    async with client("admin") as c:
        await cache.set("icons:12345", json.dumps({"check": "999"}), ex=10)
        data = dict(
            body="Новости", button="Открыть", url="https://t.me/example", icon="check"
        )
        path = "/api/admin/channel/"
        c.headers["cookie"] = cookies["owner"]
        assert (
            await c.post(path + "preview", json=dict(data, url="http://example.org"))
        ).status_code == 400
        draft = (await c.post(path + "preview", json=data)).json()
        publish = path + "publish/" + draft["token"]
        c.headers["cookie"] = cookies["support"]
        assert (await c.post(publish)).status_code == 403
        send.assert_not_awaited()
        c.headers["cookie"] = cookies["owner"]
        assert (await c.post(publish)).json()[
            "link"
        ] == "https://t.me/SbaVPNOfficial/48"
        assert (await c.post(publish)).status_code == 409
        send.assert_awaited_once()
        args = send.await_args.kwargs
        assert args["chat_id"] == "@SbaVPNOfficial" and args["text"] == data["body"]
        button = args["reply_markup"].inline_keyboard[0][0]
        assert button.icon_custom_emoji_id == "999"
        assert (button.text, button.url) == (data["button"], data["url"])


async def test_owner_metrics(monkeypatch):
    from backend.metrics import overview
    from backend.schema import events

    async with db.begin() as d:
        u = await setup(d, monkeypatch)
        t = await add(d, tariffs, plan="trial", name="Пробный", trial=True)
        for tid, end in [(1, now() + 3600), (t, now() + 86401), (t, now() - 1)]:
            await add(
                d,
                subs,
                uid=u.id,
                tid=tid,
                remote=str(uuid4()),
                status="active",
                end=end,
            )
        oid = await add(
            d,
            orders,
            uid=u.id,
            tid=t,
            ref="trial",
            method="free",
            status="issued",
            currency="FREE",
            snapshot={"trial": True},
        )
        for _ in range(2):
            await add(d, events, oid=oid, event="issued")
        v = await checkout(d, u.id, 1, "stars", "mini")
        await stars(d, u.tg, v["ref"], 100, "XTR", "charge")
        stats = await overview(d)
        assert (
            stats["trials"]
            == stats["regular"]
            == stats["subscribers"]
            == stats["ending"]
            == 1
        )
        assert stats["activated"] == stats["purchases"] == stats["buyers"] == 1
        assert stats["revenue"] == ["100 XTR"]
        await d.execute(
            events.update().where(events.c.oid == oid).values(created=now() - 86400)
        )
        assert not (await overview(d))["activated"]
        assert (await overview(d, 7))["activated"] == 1
