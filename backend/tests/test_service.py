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
    origin = "https://" + env("DOMAIN")
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url=origin,
        headers={
            "Origin": origin,
            "X-Sba": channel,
            "X-Real-IP": uuid4().hex,
        },
    )


def next_otp(monkeypatch, secret):
    import pyotp

    from backend import security

    step = [now() // 30 * 30]
    monkeypatch.setattr(security, "now", lambda: step[0])

    def headers():
        step[0] += 30
        return {"X-Sba-OTP": pyotp.TOTP(secret).at(step[0])}

    return headers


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
        assert (await c.get("/api/admin/activity")).status_code == 403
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


async def test_settings_documents(monkeypatch):
    monkeypatch.setenv("MINI_APP_URL", "https://app.test/mini/")
    async with db.begin() as d:
        u = await register(d, 1, "Reader")
        _, caption, rows = await page(d, u, "settings")
        assert "<b>Настройки</b>" in caption
        assert [b.web_app.url for row in rows for b in row if b.web_app] == [
            "https://app.test/mini/?page=" + key for key in ("terms", "offer", "privacy")
        ]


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
        assert (await c.get("/api/admin/activity")).status_code == 200
        assert (
            await c.post("/api/admin/action/block", json={"id": 2})
        ).status_code == 200
    async with db.begin() as d:
        assert (await one(d, users, users.c.id == 2)).blocked and await count(
            d, audit
        ) > 0


async def test_schedule_preserves_old_visits():
    from backend.schema import visits

    ts = now() - 365 * 86400
    async with db.begin() as d:
        u = await register(d, 1, "Visitor")
        await d.execute(visits.insert().values(
            uid=u.id, channel="bot", day=ts // 86400, created=ts, hits=3
        ))
    await schedule()
    async with db.begin() as d:
        row = await one(d, visits, visits.c.uid == u.id, visits.c.day == ts // 86400)
        assert row and row.created == ts and row.hits == 3


async def test_scheduler(monkeypatch):
    await schedule()
    await schedule()
    monkeypatch.setattr(
        hexapi,
        "balance",
        AsyncMock(return_value={"spendable_usd": "10.00", "spendable_minor": 1000}),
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


async def test_admin_totp(monkeypatch):
    import pyotp
    from argon2 import PasswordHasher

    from backend import auth

    received = now() // 30 * 30 + 29
    clock = [received]
    monkeypatch.setattr(auth, "now", lambda: clock[0])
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
        verify = PasswordHasher.verify

        def verify_across_boundary(self, hashed, password):
            valid = verify(self, hashed, password)
            clock[0] = received + 1
            return valid

        monkeypatch.setattr(PasswordHasher, "verify", verify_across_boundary)
        assert (await login(pyotp.TOTP(key).at(received))).status_code == 200
        assert (await c.get("/api/admin/dashboard")).status_code == 403
        assert (await c.get("/api/admin/activity")).status_code == 403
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

    from backend import backup
    from backend.auth import session

    stamp = now() // 30 * 30
    monkeypatch.setattr(backup, "now", lambda: stamp)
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
    return response.headers["set-cookie"].split(";")[0], pyotp.TOTP(key).at(stamp)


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
    import pyotp
    from fastapi import Response

    from backend.auth import session

    monkeypatch.setenv("SBP_INSTRUCTIONS", "Банк")
    secret = pyotp.random_base32()
    otp = next_otp(monkeypatch, secret)
    async with db.begin() as d:
        u = await setup(d, monkeypatch)
        rid = await add(d, roles, role="owner")
        await add(d, admins, uid=1, role_id=rid, password="x", otp=seal(secret))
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
            await a.post("/api/admin/action/approve_sbp", json=data, headers=otp())
        ).status_code == 400
        assert (
            await a.post(
                "/api/admin/action/issue_invoice",
                json={"id": i, "data": {"url": "https://example.invalid/pay"}},
                headers=otp(),
            )
        ).status_code == 200
        assert (await a.get("/api/admin/problems")).json() == []
        assert (await a.get(f"/api/admin/customer/{u.id}")).json()["topups"][0][
            "id"
        ] == i
        assert (
            await c.post("/api/admin/action/approve_sbp", json=data)
        ).status_code == 403
        assert (
            await a.post("/api/admin/action/approve_sbp", json=data, headers=otp())
        ).status_code == 200
        assert (
            await a.post("/api/admin/action/approve_sbp", json=data, headers=otp())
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


async def bot_owner_fixture(tg):
    async with db.begin() as d:
        uid = (await register(d, tg, "Owner")).id
        role = await add(d, roles, role="owner")
        await add(d, admins, uid=uid, role_id=role, password="unused", otp="unused")


async def test_silver_pack(monkeypatch):
    from types import SimpleNamespace

    from aiogram.exceptions import TelegramBadRequest

    from bot import icons
    from bot.main import menu, publish_icons

    monkeypatch.setattr(icons, "ids", {})
    monkeypatch.setenv("ADMIN_IDS", "42")
    await bot_owner_fixture(42)
    bot = AsyncMock()
    bot.me.return_value = SimpleNamespace(username=env("BOT_USERNAME"))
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
    await bot_owner_fixture(42)
    monkeypatch.setattr(icons, "ids", {})
    bot = AsyncMock()
    bot.id = 888
    bot.me.return_value = SimpleNamespace(username=env("BOT_USERNAME"))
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
                    if (b.callback_data or "").startswith(("plan:", "category:"))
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
    from sqlalchemy import literal, select

    from backend.api import profile
    from backend.sales import restore_subscriptions

    monkeypatch.setenv("SUBSCRIPTION_CONNECT_PAGE", "1")
    monkeypatch.setenv("SUBSCRIPTION_PROVIDER_IMPORT", "0")
    monkeypatch.setenv("SUBSCRIPTION_PUBLIC_ORIGIN", "https://connect.example.invalid")
    monkeypatch.setenv("SUBSCRIPTION_UPSTREAM_HOSTS", "example.invalid")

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
        assert "по прежней ссылке" in caption
        account = (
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
        item = (await profile(d, account))["subscriptions"][0]
        assert item["transition"] and item["link"] == item["connect_page"]
        assert item["link"].startswith("https://connect.example.invalid/api/connect/")
        assert v["subscription_url"] not in item["link"]
        assert any(b.url == item["link"] for r in rows for b in r)
        assert any(
            b.copy_text and b.copy_text.text == item["link"] for r in rows for b in r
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
        (47, "subscription.expires_in_48h", "active", "МСК"),
        (-48, "subscription.expired", "expired", "больше не действует"),
        (72, "subscription.expired", "active", "МСК"),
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
        assert "2100" not in text and buttons[0][0].web_app.url.endswith(
            "?page=connect&sid=1"
        )
        assert buttons[1][0].copy_text.text == "https://example.invalid/s"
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
        assert buttons[0][0].callback_data.startswith("category:")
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
        assert rows[0][0].web_app.url == env("MINI_APP_URL") + "?page=connect&sid=1"
        assert rows[1][0].copy_text.text == "https://example.invalid/s"
        assert [b.callback_data for b in rows[2]] == ["subqr:1", "guide:1"]
        assert rows[3][0].callback_data == "devices:1"
        assert rows[4][0].callback_data == "buy"
        assert rows[5][0].callback_data == "subscriptions"
        assert not any((b.callback_data or "").startswith(("plan:", "packs:")) for row in rows for b in row)
        monkeypatch.setenv("SUBSCRIPTION_CONNECT_PAGE", "1")
        monkeypatch.setenv("SUBSCRIPTION_PUBLIC_ORIGIN", "https://vpn.test")
        monkeypatch.setenv("SUBSCRIPTION_UPSTREAM_HOSTS", "example.invalid")
        link = (await profile(d, u))["subscriptions"][0]["link"]
        assert link.startswith("https://vpn.test/api/connect/1/")
        assert (await page(d, u, "order:" + o.ref))[2][1][0].copy_text.text == link
        assert (await page(d, u, "sub:1"))[2][0][0].copy_text.text == link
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
        assert not any(b.web_app or b.copy_text for row in rows for b in row)
        await edit(d, subs, 1, link=seal("https://provider.invalid/sub/fixture"))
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
        assert [b.callback_data for b in rows[0]] == ["term:0"]
        assert not any(b.callback_data == "terms" for row in rows for b in row)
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
        assert fallback[0][0].callback_data == "term:0"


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
            if m["method"] in policy.methods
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
    import pyotp
    from fastapi import Response

    from backend.auth import session
    from backend.integrations.payments import adapters
    from backend.workers.main import work

    secret = pyotp.random_base32()
    otp = next_otp(monkeypatch, secret)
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
            await add(d, admins, uid=uid, role_id=rid, password="x", otp=seal(secret))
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
            await admin.post(url + "?preview=false", json=params, headers=otp())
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


async def test_separate_subscription_gateway(monkeypatch):
    from backend.gateway import app as gateway
    from backend.gateway import preflight

    monkeypatch.setenv("SUBSCRIPTION_CONNECT_PAGE", "1")
    monkeypatch.setenv("SUBSCRIPTION_PUBLIC_ORIGIN", "https://vpn.test")
    monkeypatch.setenv("SUBSCRIPTION_UPSTREAM_HOSTS", "example.invalid")
    async with db.begin() as d:
        u = await setup(d, monkeypatch)
        await add(
            d,
            subs,
            uid=u.id,
            tid=1,
            remote="s",
            status="active",
            end=now() + 3600,
            link=seal("https://example.invalid/private"),
        )
        link = (await page(d, u, "sub:1"))[2][0][0].copy_text.text
    await preflight()
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=gateway), base_url="https://vpn.test"
    ) as c:
        assert (await c.get("/api/connect/health")).status_code == 204
        assert (await c.get("/api/me")).status_code == 404
        assert (await c.get("/api/admin/dashboard")).status_code == 404
        page_html = (await c.get(link)).text
        assert "incy://import/" + link in page_html and "Happ" in page_html
        assert "example.invalid" not in page_html
    monkeypatch.setenv("SUBSCRIPTION_UPSTREAM_HOSTS", "unlisted.invalid")
    with pytest.raises(SystemExit) as exc:
        await preflight()
    assert "/private" not in str(exc.value)


@pytest.mark.parametrize("discount", [False, True])
async def test_bot_stars_funding_and_spend(monkeypatch, discount):
    from backend.funding import credits

    async with db.begin() as d:
        u = await setup(d, monkeypatch)
        assert any(
            b.callback_data == "fund"
            for row in (await page(d, u, "balance"))[2]
            for b in row
        )
        assert "100 ⭐" in (await page(d, u, "fund"))[2][0][1].text
        await page(d, u, "fund:100")
        await page(d, u, "fund:100")
        assert await count(d, orders) == 1
        o = await one(d, orders)
        assert o.tid is None and o.currency == "XTR" and o.amount == 100
        assert await credits(d, u.id) == 0
        with pytest.raises(HTTPException):
            await stars(d, u.tg, o.ref, 99, "XTR", "bad")
        with pytest.raises(HTTPException):
            await stars(d, 1, o.ref, 100, "XTR", "bad")
        await stars(d, u.tg, o.ref, 100, "XTR")
        for _ in range(2):
            await stars(d, u.tg, o.ref, 100, "XTR", "test-fund")
        assert await credits(d, u.id) == 100
        assert not await count(d, jobs, jobs.c.kind == "issue")
        assert "зачислены" in (await page(d, u, "order:" + o.ref))[1]
        await cache.delete(f"promo:{u.id}")
        if discount:
            await cache.set(f"promo:{u.id}", "A", ex=30)
        buttons = (await page(d, u, "plan:1"))[2]
        action = next(
            b.callback_data
            for row in buttons
            for b in row
            if (b.callback_data or "").startswith("spend:")
        )
        assert len(action.encode()) <= 64
        await page(d, u, action)
        await page(d, u, action)
        assert await credits(d, u.id) == (20 if discount else 0)
        assert await count(d, jobs, jobs.c.kind == "issue") == 1
        with pytest.raises(HTTPException):
            await checkout(d, u.id, 1, "prepaid", "mini")
        with pytest.raises(HTTPException):
            await checkout(d, u.id, 1, "prepaid", "site")


@pytest.mark.parametrize(
    "method,amount,currency",
    [
        ("xrocket", 1000000, "USDT"),
        ("usdt", 1000000, "USDT"),
        ("ton", 500000000, "TON"),
        ("lave", 100, "USD"),
    ],
)
async def test_provider_funding_only_site(monkeypatch, method, amount, currency):
    from backend.integrations.payments import adapters
    from backend.sales import reconcile
    from backend.wallet import balance

    monkeypatch.setenv("TOPUP_USDT_PER_USD", "1")
    monkeypatch.setenv("TOPUP_TON_PER_USD", "0.5")
    monkeypatch.setenv("LAVE_API_KEY", "test_only")
    monkeypatch.setenv("XROCKET_TOKEN", "test_only")
    await cache.set("usd:rub", json.dumps(dict(rate="100", updated=now(), date="test")))
    async with db.begin() as d:
        u = await setup(d, monkeypatch)
        for m in ["wallet", method]:
            await add(d, providers, name=m, enabled=True)
    async with client("mini") as c:
        await c.post("/api/login", json={"data": signed()})
        assert (
            await c.post("/api/funding", json=dict(method=method, rub=100))
        ).status_code == 403
    async with client() as c:
        await c.post("/api/login", json={"data": await code_for(u.id)})
        assert method in (await c.get("/api/me")).json()["funding"]
        data = dict(method=method, rub=100)
        preview = (await c.post("/api/funding", json=data)).json()
        assert preview["amount"] == amount and preview["currency"] == currency
        data["quote"] = preview["quote"]
        assert (
            await c.post("/api/funding", json={**data, "rub": 200})
        ).status_code == 409
        order = (await c.post("/api/funding", json=data)).json()
        assert order == (await c.post("/api/funding", json=data)).json()
    async with db.begin() as d:
        assert await balance(d, u.id) == 0
        o = await one(d, orders)
        assert o.ref == order["ref"] and o.tid is None
        await edit(d, orders, o.id, provider_id="test-id")
        monkeypatch.setattr(
            adapters[method], "check", AsyncMock(return_value=("paid", 0))
        )
        for _ in range(2):
            await reconcile(d, await one(d, orders, lock=True))
        assert await balance(d, u.id) == 10000
        assert await count(d, payments) == 1 and not await count(
            d, jobs, jobs.c.kind == "issue"
        )
    await cache.delete("usd:rub")


async def test_ruble_catalog_and_provider_activation(monkeypatch):
    from decimal import Decimal

    from backend.funding import funding, funding_options
    from backend.sales import catalog
    from scripts.rubles import publish

    monkeypatch.setenv("TOPUP_USDT_PER_USD", "1")
    monkeypatch.setenv("XROCKET_TOKEN", "test")
    monkeypatch.setenv("XROCKET_WEBHOOK_SECRET", "test")
    await cache.set("usd:rub", json.dumps(dict(rate="80", date="test", updated=now())))
    async with db.begin() as d:
        u = await setup(d, monkeypatch)
        await publish(d, u.id, Decimal(80))
        await publish(d, u.id, Decimal(90))
        assert (await catalog(d, "mini"))[0]["prices"] == {"wallet": 10400}
        assert {"usdt", "xrocket"} <= set(await funding_options(d))
        assert (await catalog(d, "site"))[0]["prices"]["xrocket"] == 1300000
        for key in [
            "balance",
            "fund",
            "fund:100",
            "buy",
            "terms",
            "term:30",
            "category:1",
            "plan:1",
        ]:
            _, body, rows = await page(d, u, key)
            screen = body + " ".join(b.text for row in rows for b in row)
            assert "₽" in screen and "⭐" not in screen and "звёзд" not in screen
        with pytest.raises(HTTPException):
            await funding(d, u.id, "stars", 100, bot=True)
        with pytest.raises(HTTPException):
            await checkout(d, u.id, 1, "stars", "mini")
        assert await count(d, orders) == 0
        result = await checkout(d, u.id, 1, "wallet", "site", preview=True)
        assert result["amount"] == 10400 and result["currency"] == "RUB"
    await cache.delete("usd:rub")


async def chat_payments(d, monkeypatch):
    from decimal import Decimal

    from scripts.rubles import publish

    u = await setup(d, monkeypatch)
    await cache.delete(f"promo:{u.id}")
    monkeypatch.setenv("TOPUP_USDT_PER_USD", "1")
    monkeypatch.setenv("TOPUP_TON_PER_USD", "0.5")
    monkeypatch.setenv("SBP_INSTRUCTIONS", "Банк тест")
    for key in [
        "XROCKET_TOKEN",
        "XROCKET_WEBHOOK_SECRET",
        "LAVE_API_KEY",
        "LAVE_WEBHOOK_SECRET",
    ]:
        monkeypatch.setenv(key, "test_only")
    await cache.set(
        "usd:rub", json.dumps(dict(rate="100", date="test", updated=now())), ex=300
    )
    await publish(d, u.id, Decimal(100), bot=True)
    return u


def callback(rows, action):
    result = next(
        b.callback_data
        for row in rows
        for b in row
        if (b.callback_data or "").split(":")[0] == action
    )
    assert len(result.encode()) <= 64
    return result


async def test_chat_sbp_and_ruble_purchase(monkeypatch):
    from backend.schema import topups
    from backend.wallet import balance, review
    from bot.rubles import parse_amount

    async with db.begin() as d:
        u = await chat_payments(d, monkeypatch)
        assert callback((await page(d, u, "menu"))[2], "fund") == "fund"
        assert callback((await page(d, u, "plan:1"))[2], "sum") == "sum:130"
        await page(d, u, "customrub")
        assert await cache.getdel("input:2") == "customrub"
        assert parse_amount(" 500 ") == 500
        for bad in ["-200", "0", "9", "100001", "100.5"]:
            with pytest.raises(HTTPException):
                parse_amount(bad)
        from backend.wallet import issue_invoice

        role = await add(d, roles, role="owner")
        await add(d, admins, uid=1, role_id=role, password="x", otp="x")
        methods = (await page(d, u, "sum:500"))[2]
        confirm = (await page(d, u, callback(methods, "sbprub")))[2]
        _, text, _ = await page(d, u, callback(confirm, "sbpcreate"))
        assert (
            "Банк тест" not in text
            and "Заявка отправлена" in text
            and await balance(d, u.id) == 0
        )
        with pytest.raises(HTTPException):
            await page(d, u, "sbpcreate:500")
        with pytest.raises(HTTPException):
            await page(d, await one(d, users, users.c.id == 1), "sbpinfo:1")
        assert await count(d, topups) == 1
        with pytest.raises(HTTPException):
            await review(d, 1, 1, True, "BANK-2222", "")
        for uid, url in [
            (2, "https://example.invalid/pay"),
            (1, "http://example.invalid/pay"),
        ]:
            with pytest.raises(HTTPException):
                await issue_invoice(d, uid, 1, url)
        url = "https://example.invalid/pay"
        await issue_invoice(d, 1, 1, url)
        assert (await page(d, u, "sbpinfo:1"))[2][0][0].url == url
        assert await balance(d, u.id) == 0
        with pytest.raises(HTTPException):
            await issue_invoice(d, 1, 1, url)
        await review(d, 1, 1, True, "BANK-2222", "")
        assert await balance(d, u.id) == 50000
        pay = callback((await page(d, u, "plan:1"))[2], "rubpay")
        for _ in range(2):
            await page(d, u, pay)
        assert await balance(d, u.id) == 37000
        assert await count(d, jobs, jobs.c.kind == "issue") == 1
        assert await count(d, payments) == 1
        await edit(
            d,
            settings,
            (await one(d, settings, settings.c.key == "rub_catalog")).id,
            value={"enabled": True},
        )
        with pytest.raises(HTTPException):
            await page(d, u, pay)


@pytest.mark.parametrize(
    "key,method", [("fx", "xrocket"), ("fu", "usdt"), ("ft", "ton"), ("fl", "lave")]
)
async def test_bot_provider_invoice(monkeypatch, key, method):
    from backend.integrations.payments import adapters
    from backend.sales import reconcile
    from backend.wallet import balance
    from backend.workers.main import work

    async with db.begin() as d:
        u = await chat_payments(d, monkeypatch)
        options = (await page(d, u, "sum:100000"))[2]
        screen = await page(d, u, callback(options, key))
        confirm = callback(screen[2], key)
        assert "К оплате" in screen[1]
        with pytest.raises(HTTPException):
            await page(d, u, confirm.replace(":100000:", ":500:"))
        await page(d, u, confirm)
        await page(d, u, confirm)
        assert await count(d, orders) == 1
        o = await one(d, orders)
        assert o.method == method and o.snapshot["chat"]
        monkeypatch.setattr(
            adapters[method],
            "create",
            AsyncMock(return_value=("fixture", "https://example.invalid/pay")),
        )
        await work(d, await one(d, jobs, jobs.c.kind == "invoice"), None)
        assert not await one(d, notes, notes.c.key == "invoice:" + o.ref)
        assert not any(
            b.callback_data == "order:" + o.ref
            for row in (await page(d, u, "fund"))[2]
            for b in row
        )
        note = await one(d, notes, notes.c.key == "update-invoice:" + o.ref)
        from types import SimpleNamespace

        from backend.workers.main import deliver

        bot = SimpleNamespace(
            id=1, edit_message_caption=AsyncMock(), send_message=AsyncMock()
        )
        job = SimpleNamespace(target=note.id, kind="notify")
        await cache.set(f"screen:{u.id}", "77|order:" + o.ref, ex=30)
        await deliver(d, bot, job)
        assert bot.edit_message_caption.await_args.kwargs["message_id"] == 77
        await cache.delete(f"screen:{u.id}")
        await deliver(d, bot, job)
        bot.edit_message_caption.assert_awaited_once()
        bot.send_message.assert_not_called()
        assert (await page(d, u, "order:" + o.ref))[2][0][
            0
        ].url == "https://example.invalid/pay"
        assert await balance(d, u.id) == 0
        monkeypatch.setattr(
            adapters[method], "check", AsyncMock(return_value=("paid", 0))
        )
        for _ in range(2):
            await reconcile(d, await one(d, orders, lock=True))
        assert await balance(d, u.id) == 10000000
        assert not await count(d, jobs, jobs.c.kind == "issue")


async def test_manual_crypto_and_deposit_program(monkeypatch):
    from backend.admin import Action
    from backend.admin import apply_action as act
    from backend.referrals import referral_info, statistics
    from backend.schema import topups
    from backend.wallet import balance, issue_invoice, review

    async with db.begin() as d:
        u = await chat_payments(d, monkeypatch)
        owner = await register(d, 3, "Owner")
        role = await add(d, roles, role="owner")
        await add(d, admins, uid=owner.id, role_id=role, password="x", otp="x")
        await act(
            "referral",
            Action(
                data={
                    "on_deposit": True,
                    "deposit_percent": 20,
                    "threshold_rub": 120,
                    "welcome_rub": 5,
                    "inviter_rub": 10,
                }
            ),
            d,
            owner,
        )
        assert callback((await page(d, u, "sum:10"))[2], "manual") == "manual:10"
        with pytest.raises(HTTPException):
            await page(d, u, "sum:9")
        await page(d, u, "requestcrypto:120")
        t = await one(d, topups)
        assert not t.invoice and await one(d, notes, notes.c.key == "crypto:1:3")
        with pytest.raises(HTTPException):
            await issue_invoice(d, u.id, t.id, "https://example.invalid/pay")
        with pytest.raises(HTTPException):
            await review(d, owner.id, t.id, True, "TX01", "")
        await issue_invoice(d, owner.id, t.id, "https://example.invalid/pay")
        assert (await page(d, u, "sbpinfo:1"))[2][0][
            0
        ].url == "https://example.invalid/pay"
        assert await balance(d, u.id) == 0
        from types import SimpleNamespace

        from backend.admin import listing
        from backend.workers.main import deliver

        record = (await listing("sbp_requests", d=d, u=owner))[0]
        assert record["invoice_ready"] and "invoice" not in record
        note = await one(d, notes, notes.c.key == "manual-ready:1")
        bot = SimpleNamespace(
            id=1, edit_message_caption=AsyncMock(), send_message=AsyncMock()
        )
        await cache.set(f"screen:{u.id}", "99|sbpinfo:1", ex=30)
        await deliver(d, bot, SimpleNamespace(target=note.id, kind="notify"))
        await cache.delete(f"screen:{u.id}")
        assert bot.edit_message_caption.await_args.kwargs["message_id"] == 99
        bot.send_message.assert_not_called()
        await review(d, owner.id, t.id, True, "TX01", "")
        with pytest.raises(HTTPException):
            await review(d, owner.id, t.id, True, "TX01", "")
        assert await balance(d, u.id) == 12500
        assert (await referral_info(d, 1))["available"] == 3400
        await page(d, u, "sbpcreate:10")
        await issue_invoice(d, owner.id, 2, "https://example.invalid/sbp")
        await review(d, owner.id, 2, True, "TX02", "")
        assert await balance(d, u.id) == 13500
        stats = await statistics(d, 1)
        assert (
            stats["funded"] == 1
            and stats["total"] == 3600
            and stats["conversion"] == 100
        )
        for key in ("referral", "refqr", "refshare", "refstats", "reflist"):
            section, caption, buttons = await page(
                d, await one(d, users, users.c.id == 1), key
            )
            if key == "referral":
                assert "Доходы по типам" not in caption and "Ваша ссылка" in caption
            if key == "refstats":
                assert "Доходы по типам" in caption
            assert section == "referral" and buttons and len(caption) < 1024


async def test_ruble_editor_and_access(monkeypatch):
    from backend.admin import Action
    from backend.admin import apply_action as act

    async with db.begin() as d:
        u = await chat_payments(d, monkeypatch)
        t = await one(d, tariffs, tariffs.c.id == 1)
        b = Action(
            id=1,
            data={
                "previous": t.prices["wallet"],
                "discount": t.discount,
                "kopecks": 13950,
            },
        )
        await act("rub_price", b, d, u)
        with pytest.raises(HTTPException):
            await act("rub_price", b, d, u)
        assert (await one(d, tariffs, tariffs.c.id == 1)).prices == {
            **t.prices,
            "wallet": 13950,
        }
        assert "139.50" in (await page(d, u, "plan:1"))[1]
        await act(
            "funding", Action(data={"minimum_rub": 30, "manual_crypto": False}), d, u
        )
        with pytest.raises(HTTPException):
            await page(d, u, "sum:29")
        assert callback((await page(d, u, "amount:fx"))[2], "fx") == "fx:30"
        assert not any(
            b.callback_data == "login"
            for row in (await page(d, u, "profile"))[2]
            for b in row
        )
        assert callback((await page(d, u, "settings"))[2], "login") == "login"


async def test_bot_device_ownership(monkeypatch):
    async with db.begin() as d:
        u = await setup(d, monkeypatch)
        parent = await one(d, users, users.c.id == 1)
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
        get = AsyncMock(return_value=[{"id": 7, "name": "Laptop", "hwid": "private"}])
        delete = AsyncMock()
        monkeypatch.setattr(hexapi, "devices", get)
        monkeypatch.setattr(hexapi, "remove", delete)
        assert callback((await page(d, u, "sub:1"))[2], "devices") == "devices:1"
        screen = await page(d, u, "devices:1")
        assert "1 из 2" in screen[1] and "private" not in screen[1]
        confirm = await page(d, u, callback(screen[2], "unlink"))
        delete.assert_not_called()
        key = callback(confirm[2], "unlinkyes")
        with pytest.raises(HTTPException):
            await page(d, parent, key)
        await page(d, u, key)
        delete.assert_awaited_once_with("sub", 7)


async def test_owner_price_list(monkeypatch):
    from sqlalchemy import select

    from backend.core import rows
    from backend.sales import catalog
    from scripts.prices import apply_prices

    async with db.begin() as d:
        owner = await register(d, 1, "Owner")
        expected = {}
        for days, amounts in [
            (14, [69, 99, 119]),
            (30, [139, 179, 249]),
            (90, [309, 439, 649]),
            (180, [539, 749, 999]),
            (360, [819, 1099, 1499]),
            (0, [1999]),
        ]:
            for devices, rub in zip([2, 5, 15] if days else [15], amounts, strict=True):
                i = await add(
                    d,
                    tariffs,
                    plan=str(uuid4()),
                    name="VPN",
                    days=days,
                    devices=devices,
                    enabled=True,
                    prices={"wallet": 123, "stars": 90},
                )
                expected[i] = rub * 100
        for changes in (dict(trial=True), dict(enabled=False), dict(days=31)):
            await add(
                d,
                tariffs,
                plan=str(uuid4()),
                name="Other",
                **{**dict(days=30, devices=2, enabled=True), **changes},
            )
        assert await apply_prices(d, owner.id) == 16
        for t in await rows(d, select(tariffs)):
            assert t["prices"] == (
                {"wallet": expected[t["id"]], "stars": 90}
                if t["id"] in expected
                else {}
            )
        await add(d, providers, name="wallet", enabled=True)
        await add(d, settings, key="rub_catalog", value={"enabled": True})
        for channel in ["mini", "site"]:
            assert {
                t["id"]: t["prices"]["wallet"]
                for t in await catalog(d, channel)
                if t["id"] in expected
            } == expected
        await edit(d, tariffs, 1, prices={"wallet": 11900})
        assert await apply_prices(d, owner.id) == 0
        assert (await one(d, tariffs, tariffs.c.id == 1)).prices["wallet"] == 11900


async def test_stars_alongside_rubles(monkeypatch):
    from backend.funding import credits
    from backend.integrations.payments import adapters
    from backend.wallet import balance
    from backend.workers.main import work
    from bot.rubles import diagnostics

    async with db.begin() as d:
        u = await chat_payments(d, monkeypatch)
        assert callback((await page(d, u, "fund"))[2], "starpack") == "starpack"
        choices = (await page(d, u, "sum:10"))[2]
        for method in ["starpack", "fl", "fx", "fu", "ft"]:
            callback(choices, method)
        assert "100 ⭐ → 130.00 ₽" in [
            b.text for row in (await page(d, u, "starpack"))[2] for b in row
        ]
        await page(d, u, "starpack:100")
        await page(d, u, "starpack:100")
        assert await count(d, orders) == 1
        o = await one(d, orders)
        monkeypatch.setattr(
            adapters["stars"],
            "create",
            AsyncMock(return_value=("fixture", "https://example.invalid/pay")),
        )
        await work(d, await one(d, jobs, jobs.c.kind == "invoice"), None)
        assert await one(d, notes, notes.c.key == "update-invoice:" + o.ref)
        assert not await one(d, notes, notes.c.key == "invoice:" + o.ref)
        await stars(d, u.tg, o.ref, 100, "XTR", "fixture")
        await stars(d, u.tg, o.ref, 100, "XTR", "fixture")
        assert await credits(d, u.id) == 0 and await balance(d, u.id) == 13000
        assert callback((await page(d, u, "plan:1"))[2], "rubpay")
        assert callback(choices, "starpack") == "starpack:8"
        assert "10.40 ₽" in (await page(d, u, "starpack:8"))[1]
        monkeypatch.setenv("CRYPTO_TOKEN", "")
        report = await diagnostics(d)
        assert "CRYPTO_TOKEN" in report and "test_only" not in report


async def test_single_lifetime_offer(monkeypatch):
    from backend.sales import catalog

    uids = []
    async with db.begin() as d:
        u = await chat_payments(d, monkeypatch)
        for devices in (2, 15, 15):
            uids.append(
                await add(
                    d,
                    tariffs,
                    plan=str(uuid4()),
                    name="Премиум",
                    days=0,
                    devices=devices,
                    enabled=True,
                    prices={"wallet": 199900},
                )
            )
        for channel in ("site", "mini"):
            lifetime = [t for t in await catalog(d, channel) if not t["days"]]
            assert [(t["id"], t["name"], t["prices"]["wallet"]) for t in lifetime] == [
                (uids[1], "Навсегда", 199900)
            ]
        assert callback((await page(d, u, "term:0"))[2], "plan") == f"plan:{uids[1]}"
        with pytest.raises(HTTPException, match="актуальный тариф"):
            await checkout(d, u.id, uids[0], "wallet", "site", preview=True)


async def test_force_ruble_price_list(monkeypatch):
    from backend.sales import catalog
    from scripts.prices import apply_prices

    async with db.begin() as d:
        u = await register(d, 1, "Owner")

        async def plan(days, devices, discount=0):
            return await add(
                d,
                tariffs,
                plan=str(uuid4()),
                name="VPN",
                days=days,
                devices=devices,
                enabled=True,
                prices={"wallet": 123, "stars": 90},
                discount=discount,
            )

        i = await plan(30, 2, 17)
        assert await apply_prices(d, u.id) == 1
        await edit(d, tariffs, i, prices={"wallet": 999, "stars": 90})
        other = await plan(30, 2)
        forever = await plan(0, 5)
        custom = await plan(45, 5)
        assert await apply_prices(d, u.id, force=True) == 3
        assert await apply_prices(d, u.id, force=True) == 0
        for channel in ("mini", "site"):
            data = await catalog(d, channel)
            assert {
                t["id"]: t["prices"]["wallet"] * (100 - t["discount"]) // 100
                for t in data
            } == {i: 13900, other: 13900, forever: 199900, custom: 123}
        assert (await one(d, tariffs, tariffs.c.id == i)).prices["stars"] == 90
        assert "139 ₽" in (await page(d, u, "term:30"))[1]
        assert "1999 ₽" in (await page(d, u, "term:0"))[1]


async def test_star_rate_preserves_legacy_invoice(monkeypatch):
    from backend.funding import credits
    from backend.wallet import balance

    async with db.begin() as d:
        u = await chat_payments(d, monkeypatch)
        await add(
            d,
            orders,
            uid=u.id,
            ref="old-invoice",
            method="stars",
            amount=100,
            currency="XTR",
            status="pending",
            expires=now() + 600,
            snapshot={"deposit": 100, "chat": True, "name": "old"},
        )
        await page(d, u, "starpack:100")
        current = await one(d, orders, orders.c.ref != "old-invoice")
        assert current.snapshot["deposit"] == 13000
        assert current.snapshot["star_kopecks"] == 130
        with pytest.raises(HTTPException):
            await stars(d, u.tg, current.ref, 99, "XTR", "underpaid")
        assert await balance(d, u.id) == 0
        await stars(d, u.tg, "old-invoice", 100, "XTR", "legacy")
        await stars(d, u.tg, current.ref, 100, "XTR", "new")
        assert await balance(d, u.id) == 13000
        assert await credits(d, u.id) == 100


async def test_payment_wizard():
    from scripts.payment_env import configure

    raw = "DOMAIN=test.local\nOTHER=${DOMAIN}\nCRYPTO_TOKEN=existing\nSBP_INSTRUCTIONS="
    answers = iter(["Банк #1 +70000000000", "token", "test$secret", "", "1,01", ""])
    data, selected = configure(raw, ["xrocket", "usdt", "sbp"], lambda _: next(answers))
    assert selected == ["xrocket", "usdt", "sbp"]
    assert "OTHER=${DOMAIN}\nCRYPTO_TOKEN=existing\n" in data
    assert "SBP_INSTRUCTIONS='Банк #1 +70000000000'" in data
    assert "XROCKET_WEBHOOK_SECRET='test$secret'" in data
    assert "TOPUP_USDT_PER_USD='1.01'" in data
    assert configure(data, selected, lambda _: "") == (data, selected)
    assert configure("", ["sbp"], lambda _: "") == ("", ["sbp"])
    for bad in ["a\nB=2", "x'y"]:
        with pytest.raises(SystemExit):
            configure("", ["sbp"], lambda _: bad)
    with pytest.raises(SystemExit):
        configure(raw + "\nSBP_INSTRUCTIONS=duplicate", ["sbp"], lambda _: "abc")


async def test_payment_setup_selected(monkeypatch, capsys):
    from scripts.payment_setup import main, validate

    monkeypatch.setenv("ADMIN_IDS", "1")
    async with db.begin() as d:
        await setup(d, monkeypatch)
        with pytest.raises(SystemExit, match="владелец"):
            await validate(d, ["sbp"])
        role = await add(d, roles, role="owner")
        await add(d, admins, uid=1, role_id=role, password="x", otp="x")
        before = (await one(d, tariffs)).prices
    for key in [
        "SBP_INSTRUCTIONS",
        "CRYPTO_TOKEN",
        "XROCKET_TOKEN",
        "XROCKET_WEBHOOK_SECRET",
    ]:
        monkeypatch.setenv(key, "fixture_only")
    monkeypatch.setenv("TOPUP_USDT_PER_USD", "1")
    await cache.set("usd:rub", json.dumps(dict(rate="100", updated=now())), ex=300)
    await main("enable", "sbp", "usdt", "xrocket")
    await main("check")
    assert "fixture_only" not in capsys.readouterr().out
    async with db.begin() as d:
        assert (await one(d, tariffs)).prices == before
        u = await one(d, users, users.c.id == 2)
        from bot.rubles import amount_target

        monkeypatch.delenv("SBP_INSTRUCTIONS", raising=False)
        _, caption, rows = await page(d, u, "fund")
        assert "Выберите способ оплаты" in caption
        info = " ".join(b.text for row in rows for b in row)
        assert callback(rows, "amount") == "amount:sbprub"
        assert not any(
            (b.callback_data or "").startswith("sum:") for row in rows for b in row
        )
        for method in ("sbprub", "fx", "fu"):
            amounts = (await page(d, u, "amount:" + method))[2]
            assert callback(amounts, method) == method + ":10"
            await page(d, u, callback(amounts, "customrub"))
            assert (
                amount_target(await cache.getdel("input:2"), "77", 10) == method + ":77"
            )
        assert all(
            label in info for label in ("СБП, вручную", "xRocket", "@send")
        )
        buttons = (await page(d, u, "sum:10"))[2]
        for key in ("sbprub", "fx", "fu"):
            callback(buttons, key)
        assert not await one(
            d, providers, providers.c.name == "ton", providers.c.enabled
        )
        await page(d, u, "sbpcreate:10")
        assert await one(d, notes, notes.c.key == "sbp_link:1:1")


async def test_private_version(monkeypatch):
    from types import SimpleNamespace

    from bot.main import VERSION, commands, version

    monkeypatch.setenv("ADMIN_IDS", "42")
    await bot_owner_fixture(42)
    m = SimpleNamespace(
        chat=SimpleNamespace(type="private"),
        from_user=SimpleNamespace(id=7),
        answer=AsyncMock(),
    )
    assert "version" not in commands
    await version(m)
    m.from_user.id = 42
    m.chat.type = "group"
    await version(m)
    m.answer.assert_not_called()
    m.chat.type = "private"
    await version(m)
    assert VERSION in m.answer.await_args.args[0]


async def test_activity_report(monkeypatch):
    from backend.activity import report, visit
    from backend.schema import events, wallet_entries
    from backend.wallet import minimum_rub

    async with db.begin() as d:
        u = await setup(d, monkeypatch)
        assert await minimum_rub(d) == 10
        await visit(d, u.id, "bot")
        await visit(d, u.id, "bot")
        await visit(d, u.id, "mini")
        await add(d, wallet_entries, uid=u.id, ref="sbp:secret", amount=1234)
        await add(d, wallet_entries, uid=u.id, ref="welcome:2", amount=500)
        await add(d, wallet_entries, uid=u.id, ref="order:invisible", amount=-100)
        for k in ("trial", "purchase", "unpaid"):
            i = await add(
                d,
                orders,
                uid=u.id,
                tid=1,
                method="wallet",
                currency="RUB",
                amount=0 if k == "trial" else 13900,
                status="issued" if k != "unpaid" else "pending",
                ref=k,
                snapshot={"name": "Про", "trial": k == "trial"},
            )
            if k == "trial":
                await add(d, events, oid=i, event="issued")
            if k == "purchase":
                await add(
                    d, payments, oid=i, charge="secret", amount=13900, currency="RUB"
                )
        data = await report(d, 7, "", "", 0)
        assert data["conversion"] == dict(started=1, converted=1)
        assert data["summary"] == dict(
            registrations=2,
            visitors=1,
            trials=1,
            purchases=1,
            renewals=0,
            deposits=1,
            kopecks=1234,
        )
        assert "secret" not in str(data)
        assert (await report(d, 7, "trial", "1", 0))["items"] == []
        assert sorted(
            x["hits"] for x in (await report(d, 7, "visit", "2", 0))["items"]
        ) == [1, 2]
        assert not (await report(d, 7, "", "", 1))["items"]


async def test_clean_reminder(monkeypatch):
    from types import SimpleNamespace

    from backend.workers.main import deliver, remind

    async with db.begin() as d:
        u = await chat_payments(d, monkeypatch)
        end = now() + 47 * 3600
        sid = await add(
            d, subs, uid=u.id, tid=1, remote="test", status="active", end=end
        )
        await remind(d, sid, u.id, end, now() - 86400 * 4, now())
        note = await one(d, notes, notes.c.key.like("expire:%"))
        assert "/" not in note.body
        await cache.delete(f"send:{u.id}")
        bot = SimpleNamespace(id=1, send_message=AsyncMock())
        await deliver(d, bot, SimpleNamespace(target=note.id, kind="notify"))
        call = bot.send_message.await_args
        assert "/" not in call.args[1] and "МСК" in call.args[1]
        assert (
            call.kwargs["reply_markup"].inline_keyboard[0][0].callback_data
            == f"plan:1:{sid}"
        )


@pytest.mark.parametrize("lifetime,decline", [(False, False), (True, True)])
async def test_pack_purchase(monkeypatch, lifetime, decline):
    from backend.schema import traffic_sales, wallet_entries
    from backend.traffic import issue, offers, purchase
    from backend.wallet import balance

    async with db.begin() as d:
        u = await chat_payments(d, monkeypatch)
        await edit(d, tariffs, 1, traffic=2**30, days=0 if lifetime else 30)
        sid = await add(
            d, subs, uid=u.id, tid=1, remote="sub", status="active", end=now() + 3600
        )
        await add(d, wallet_entries, uid=u.id, amount=50000, ref="sbp:fixture")
        monkeypatch.setattr(
            hexapi,
            "plans",
            AsyncMock(
                return_value={
                    "traffic_packs": [dict(gb=10, price_minor=67)],
                    "lifetime": {"traffic_packs": [dict(gb=50, price_minor=270)]},
                }
            ),
        )
        monkeypatch.setattr(
            hexapi,
            "info",
            AsyncMock(
                return_value=dict(
                    subscription_id="sub",
                    is_trial=False,
                    status="active",
                    traffic_limit_bytes=2**30,
                )
            ),
        )
        monkeypatch.setattr(
            hexapi, "balance", AsyncMock(return_value=dict(spendable_minor=1000))
        )
        page_rows = (await page(d, u, f"sub:{sid}"))[2]
        assert callback(page_rows, "packs") == f"packs:{sid}"
        (pack,) = await offers(d, u.id, sid, True)
        assert pack["gb"] == (50 if lifetime else 10) and pack["amount"] == (
            29900 if lifetime else 7900
        )
        ref = pack["quote"]
        with pytest.raises(HTTPException):
            await purchase(d, 1, ref, True)
        hexapi.balance.return_value = {"spendable_minor": 0}
        with pytest.raises(HTTPException):
            await purchase(d, u.id, ref, True)
        assert await balance(d, u.id) == 50000
        hexapi.balance.return_value = {"spendable_minor": 1000}
        await purchase(d, u.id, ref, True)
        await purchase(d, u.id, ref, True)
        assert await balance(d, u.id) == 50000 - pack["amount"]
        result = dict(
            custom_id=ref,
            subscription=dict(subscription_id="sub", traffic_limit_bytes=11 * 2**30),
            gb_added=10,
            charged_minor=67,
        )
        send = AsyncMock(
            side_effect=[
                ProviderError("operation_in_progress"),
                ProviderError("max_charge_exceeded") if decline else result,
            ]
        )
        monkeypatch.setattr(hexapi, "traffic", send)
        with pytest.raises(ProviderError):
            await issue(d, 1)
        await issue(d, 1)
        await issue(d, 1)
        assert (
            send.await_count == 2 and send.await_args_list[0] == send.await_args_list[1]
        )
        assert (await one(d, traffic_sales)).status == (
            "refunded" if decline else "issued"
        )
        assert await balance(d, u.id) == (50000 if decline else 42100)
        await edit(d, tariffs, 1, trial=True)
        with pytest.raises(HTTPException):
            await offers(d, u.id, sid, True)
        assert not any(
            b.callback_data and b.callback_data.startswith(("plan:", "packs:"))
            for row in (await page(d, u, f"sub:{sid}"))[2]
            for b in row
        )


async def test_pack_prices(monkeypatch):
    from backend.admin import Action
    from backend.admin import apply_action as act
    from backend.traffic import catalog

    async with db.begin() as d:
        u = await setup(d, monkeypatch)
        monkeypatch.setattr(
            hexapi,
            "plans",
            AsyncMock(
                return_value={
                    "traffic_packs": [
                        dict(gb=gb, price_minor=c)
                        for gb, c in [(10, 67), (50, 270), (100, 472), (200, 700)]
                    ]
                }
            ),
        )
        assert [x["amount"] for x in await catalog(d)] == [7900, 29900, 50900, 0]
        await act("traffic_prices", Action(data={"term_10": 90, "term_50": 0}), d, u)
        assert [x["amount"] for x in await catalog(d)] == [9000, 0, 50900, 0]


async def test_mini_wallet_and_failed_fulfillment(monkeypatch):
    from backend.operations import daily, low_balance, problems, resolve
    from backend.schema import wallet_entries
    from backend.wallet import balance

    async with db.begin() as d:
        u = await chat_payments(d, monkeypatch)
        role = await add(d, roles, role="owner")
        await add(d, admins, uid=1, role_id=role, password="x", otp="x")
        await add(d, wallet_entries, uid=u.id, amount=20000, ref="sbp:fixture")
        preview = await checkout(d, u.id, 1, "wallet", "mini", preview=True)
        assert preview["amount"] == 13000
        hexapi.plans.return_value["plans"][0]["price_minor"] = 105
        for _ in range(2):
            await checkout(d, u.id, 1, "wallet", "mini", quote=preview["quote"])
        await checkout(d, u.id, 1, "wallet", "rub_chat", quote=preview["quote"])
        assert await balance(d, u.id) == 7000
        o = await one(d, orders, orders.c.uid == u.id)
        assert o.cost == 105
        await edit(d, jobs, (await one(d, jobs, jobs.c.kind == "issue")).id, attempts=1)
        assert (await problems(d))[0]["id"] == o.id
        assert callback((await page(d, u, "history"))[2], "order") == "order:" + o.ref
        assert "Подписка" in (await page(d, u, "ledger"))[1]
        op = dict(custom_id=o.ref, status="unknown")
        monkeypatch.setattr(
            hexapi, "operation", AsyncMock(return_value=dict(operation=op))
        )
        with pytest.raises(HTTPException):
            await resolve(d, "order", o.id, "refund")
        op["status"] = "failed"
        assert (await resolve(d, "order", o.id, "refund"))["status"] == "refunded"
        with pytest.raises(HTTPException):
            await resolve(d, "order", o.id, "refund")
        assert await balance(d, u.id) == 20000
        for _ in range(2):
            await daily(d, now() + 86400)
            await low_balance(d, 15)
        assert await count(d, notes, notes.c.key.like("ops:%:daily:%")) == 1
        assert await count(d, notes, notes.c.key.like("ops:%:low:%")) == 1


async def test_change_plan_and_quota(monkeypatch):
    from backend.operations import quota
    from backend.schema import traffic_sales, wallet_entries
    from backend.traffic import issue, purchase
    from backend.wallet import balance

    async with db.begin() as d:
        u = await chat_payments(d, monkeypatch)
        plan = str(uuid4())
        target = await add(
            d,
            tariffs,
            plan=plan,
            name="Про",
            days=30,
            devices=5,
            cost=150,
            prices={"wallet": 17900},
            enabled=True,
        )
        sid = await add(
            d,
            subs,
            uid=u.id,
            tid=1,
            remote="sub",
            status="active",
            end=now() + 3600,
            traffic_cap=100,
            used=93,
        )
        await add(d, wallet_entries, uid=u.id, amount=50000, ref="sbp:fixture")
        q = dict(subscription_id="sub", new_plan_uuid=plan, charge_minor=30)
        monkeypatch.setattr(hexapi, "upgrade_quote", AsyncMock(return_value=q))
        action = callback((await page(d, u, f"sub:{sid}"))[2], "upgrade")
        option = callback((await page(d, u, action))[2], "upgradequote")
        pay = callback((await page(d, u, option))[2], "packpay")
        ref = pay.split(":")[1]
        q["charge_minor"] = 31
        with pytest.raises(HTTPException):
            await purchase(d, u.id, ref, True)
        q["charge_minor"] = 30
        for _ in range(2):
            await purchase(d, u.id, ref, True)
            await quota(d, await owned(d, u.id, sid))
        assert await count(d, notes, notes.c.key.like("quota:%")) == 1
        assert await balance(d, u.id) == 46100
        i = (await one(d, traffic_sales, traffic_sales.c.ref == ref)).id
        result = dict(
            custom_id=ref,
            charged_minor=30,
            subscription=dict(
                subscription_id="sub",
                plan_uuid=plan,
                status="active",
                end_date="2032-05-01T00:00:00Z",
                devices=5,
            ),
        )
        monkeypatch.setattr(hexapi, "upgrade", AsyncMock(return_value=result))
        await issue(d, i)
        await issue(d, i)
        assert (await owned(d, u.id, sid)).tid == target
        hexapi.upgrade.assert_awaited_once()


async def test_cancel_manual_request(monkeypatch):
    from backend.schema import topups
    from backend.wallet import cancel_request, request_topup, review

    async with db.begin() as d:
        u = await chat_payments(d, monkeypatch)
        role = await add(d, roles, role="owner")
        await add(d, admins, uid=1, role_id=role, password="x", otp="x")
        i = await request_topup(d, u.id, 1000, "sbp_link")
        with pytest.raises(HTTPException):
            await cancel_request(d, 1, i)
        await page(d, u, f"closebill:{i}")
        assert (await one(d, topups, topups.c.id == i)).status == "cancelled"
        with pytest.raises(HTTPException):
            await review(d, 1, i, True, "fixture", "")


async def test_external_hold_and_record(monkeypatch):
    from backend.operations import resolve
    from backend.schema import refund_receipts

    async with db.begin() as d:
        u = await setup(d, monkeypatch)
        order = await checkout(d, u.id, 1, "stars", "mini")
        await stars(d, u.tg, order["ref"], 100, "XTR", "fixture")
        o = await one(d, orders, orders.c.ref == order["ref"])
        monkeypatch.setattr(
            hexapi,
            "operation",
            AsyncMock(
                return_value={"operation": {"status": "failed", "custom_id": o.ref}}
            ),
        )
        with pytest.raises(HTTPException):
            await resolve(d, "order", o.id, "refund", "receipt")
        await resolve(d, "order", o.id, "hold")
        with pytest.raises(HTTPException):
            await resolve(d, "order", o.id, "retry")
        await resolve(d, "order", o.id, "refund", "receipt")
        assert await count(d, refund_receipts) == 1


async def test_star_next_page_and_expiration(monkeypatch):
    from types import SimpleNamespace

    from backend.schema import topups
    from backend.workers.main import work

    async with db.begin() as d:
        u = await setup(d, monkeypatch)
        j = SimpleNamespace(kind="star_sync", target=0, key="stars:100")
        fake = SimpleNamespace(
            get_star_transactions=AsyncMock(
                return_value=SimpleNamespace(
                    transactions=[SimpleNamespace(source=None)] * 100
                )
            )
        )
        await work(d, j, fake)
        assert (
            await count(d, jobs, jobs.c.kind == "star_sync", jobs.c.target == 100) == 1
        )
        i = await add(
            d,
            topups,
            uid=u.id,
            ref="sbp",
            method="sbp_link",
            status="pending",
            amount=1000,
        )
        await edit(d, topups, i, created=now() - 86401)
    await schedule()
    async with db.begin() as d:
        assert (await one(d, topups, topups.c.id == i)).status == "expired"


async def test_ton_coefficient_and_fallback(monkeypatch):
    from backend.funding import coefficient
    from backend.wallet import refresh_ton

    monkeypatch.setenv("TOPUP_TON_PER_USD", "0.1")
    monkeypatch.setenv("TON_LIVE_ONLY", "1")
    await cache.delete("ton:per-usd")
    assert await coefficient("ton") is None
    response = httpx.Response(
        200,
        request=httpx.Request("GET", "https://example.invalid"),
        json={"the-open-network": {"usd": 4, "last_updated_at": now()}},
    )
    monkeypatch.setattr(httpx.AsyncClient, "get", AsyncMock(return_value=response))
    await refresh_ton()
    assert str(await coefficient("ton")) == "0.25"
    await cache.delete("ton:per-usd")
    monkeypatch.setenv("TON_LIVE_ONLY", "0")
    assert str(await coefficient("ton")) == "0.1"


async def test_finish_specific_deposit(monkeypatch):
    from backend.automatic import execute
    from backend.schema import topups
    from backend.wallet import balance, credit_topup, issue_invoice, review

    async with db.begin() as d:
        u = await chat_payments(d, monkeypatch)
        role = await add(d, roles, role="owner")
        await add(d, admins, uid=1, role_id=role, password="x", otp="x")
        screen = await page(d, u, "plan:1")
        for _ in range(3):
            confirm = callback(screen[2], "finish")
            screen = await page(d, u, confirm)
        await page(d, u, confirm)
        assert await count(d, topups) == 1
        req = await one(d, topups, topups.c.uid == u.id)
        await credit_topup(d, u.id, 1000, "sbp:other")
        assert not await count(d, jobs, jobs.c.kind == "finish_purchase")
        await issue_invoice(d, 1, req.id, "https://example.invalid/sbp-order")
        await review(d, 1, req.id, True, "BANK-ORDER", "")
        await credit_topup(d, u.id, req.amount, "sbp:" + req.ref)
        assert await count(d, jobs, jobs.c.kind == "finish_purchase") == 1
        j = await one(d, jobs, jobs.c.kind == "finish_purchase")
        await execute(d, j)
        await execute(d, j)
        assert await balance(d, u.id) == 1000
        assert await count(d, payments) == 1


@pytest.mark.parametrize("change", [True, False])
async def test_renew_authorization(monkeypatch, change):
    from datetime import UTC, datetime

    from backend.automatic import configure, execute
    from backend.schema import wallet_entries
    from backend.wallet import balance

    async with db.begin() as d:
        u = await chat_payments(d, monkeypatch)
        end = now() + 1800
        sid = await add(
            d, subs, uid=u.id, tid=1, remote="sub", status="active", end=end
        )
        await add(d, wallet_entries, uid=u.id, amount=50000, ref="sbp:fixture")
        await configure(d, u.id, sid, 13000, 1)
        if change:
            await edit(d, tariffs, 1, prices={"wallet": 14000})
    await schedule()
    async with db.begin() as d:
        monkeypatch.setattr(
            hexapi,
            "info",
            AsyncMock(
                return_value=dict(
                    plan_uuid="plan",
                    status="active",
                    is_trial=False,
                    end_date=datetime.fromtimestamp(end, UTC).isoformat(),
                )
            ),
        )
        monkeypatch.setattr(hexapi, "quote", AsyncMock(return_value=100))
        await execute(d, await one(d, jobs, jobs.c.kind == "auto_renew"))
        assert await balance(d, u.id) == (50000 if change else 37000)


async def test_mini_stars_finishes_specific_order_once(monkeypatch):
    from backend.automatic import execute
    from backend.schema import events, wallet_entries
    from backend.wallet import balance

    async with db.begin() as d:
        await chat_payments(d, monkeypatch)
        role = await add(d, roles, role="owner")
        await add(d, admins, uid=1, role_id=role, password="x", otp="x")
        u = await register(d, 123, "Mini fixture")
        await add(d, wallet_entries, uid=u.id, amount=12000, ref="sbp:fixture")
    async with client("mini") as c:
        assert (await c.post("/api/login", json={"data": signed()})).status_code == 200
        offer = (
            await c.post("/api/order?preview=true", json={"tid": 1, "method": "wallet"})
        ).json()
        assert offer["rub"] == 10 and offer["amount"] == 13000
        for rub in (9,100000):
            response = await c.post("/api/funding",json=dict(method="stars",rub=rub))
            assert response.status_code in (400,422)
        assert (await c.post("/api/funding",json=dict(method="stars",rub=99999))).status_code == 200
        body = {"method": "stars", "intent": offer["intent"], "rub": 11}
        wrong = (await c.post("/api/funding", json=body)).json()
        assert (
            await c.post("/api/funding", json={**body, "quote": wrong["quote"]})
        ).status_code == 409
        body["rub"] = 10
        preview = (await c.post("/api/funding", json=body)).json()
        assert preview == {
            "amount": 8,
            "currency": "XTR",
            "deposit": 1040,
            "quote": "8",
        }
        body["quote"] = preview["quote"]
        invoice = (await c.post("/api/funding", json=body)).json()
    async with db.begin() as d:
        await stars(d, u.tg, invoice["ref"], 8, "XTR")
        await stars(d, u.tg, invoice["ref"], 8, "XTR", "fixture-charge")
        await stars(d, u.tg, invoice["ref"], 8, "XTR", "fixture-charge")
        for _ in range(2):
            await stars(d, u.tg, invoice["ref"], 8, "XTR", "fixture-second-charge")
        assert await count(d, events, events.c.event == "duplicate_charge_review") == 1
        assert await count(d, notes, notes.c.key.like("ops:1:duplicate-charge:%")) == 1
        assert await balance(d, u.id) == 13040
        j = await one(d, jobs, jobs.c.kind == "finish_purchase")
        await execute(d, j)
        await execute(d, j)
        assert await balance(d, u.id) == 40
        assert await count(d, payments) == 2  # one external credit, one RUB purchase
    async with client("mini") as c:
        assert (await c.post("/api/login", json={"data": signed()})).status_code == 200
        assert (await c.post("/api/funding", json=body)).json() == invoice
        result = (await c.get("/api/order/" + invoice["ref"])).json()
        assert result["status"] == "credited" and result["deposit"] == 1040
        assert result["purchase"]["status"] == "paid"
        assert result["purchase"]["ref"] != invoice["ref"]
        assert result["url"] == ""


async def test_site_wallet_renewal_quote_and_concurrent_confirmation(monkeypatch):
    import asyncio

    from backend.schema import wallet_entries
    from backend.wallet import balance

    async with db.begin() as d:
        u = await chat_payments(d, monkeypatch)
        sid = await add(
            d, subs, uid=u.id, tid=1, remote="sub", status="active", end=now() + 86400
        )
        await add(d, wallet_entries, uid=u.id, amount=50000, ref="sbp:fixture")
    monkeypatch.setattr(
        hexapi,
        "info",
        AsyncMock(
            return_value={"plan_uuid": "plan", "status": "active", "is_trial": False}
        ),
    )
    monkeypatch.setattr(hexapi, "quote", AsyncMock(return_value=100))
    async with client() as c:
        code = await code_for(u.id)
        assert (await c.post("/api/login", json={"data": code})).status_code == 200
        body = {"tid": 1, "renew": sid, "method": "wallet"}
        before = (await c.post("/api/order?preview=true", json=body)).json()
        async with db.begin() as d:
            await edit(d, subs, sid, end=now() + 2 * 86400)
        assert (
            await c.post("/api/order", json={**body, "quote": before["quote"]})
        ).status_code == 409
        after = (await c.post("/api/order?preview=true", json=body)).json()
        result = await asyncio.gather(
            *[
                c.post("/api/order", json={**body, "quote": after["quote"]})
                for _ in range(2)
            ]
        )
        assert [x.status_code for x in result] == [200, 200]
        assert result[0].json() == result[1].json()
    async with db.begin() as d:
        assert await balance(d, u.id) == 37000
        assert await count(d, payments) == 1
        assert await count(d, jobs, jobs.c.kind == "issue") == 1


@pytest.mark.parametrize("provider_state", ["failed", "in_progress", "not_found"])
async def test_wallet_refund_requires_verified_terminal_failure(
    monkeypatch, provider_state
):
    from backend.schema import wallet_entries
    from backend.wallet import balance
    from backend.workers.main import work

    async with db.begin() as d:
        u = await chat_payments(d, monkeypatch)
        await add(d, wallet_entries, uid=u.id, amount=20000, ref="sbp:fixture")
        v = await checkout(d, u.id, 1, "wallet", "site", preview=True)
        o = await checkout(d, u.id, 1, "wallet", "site", quote=v["quote"])
        monkeypatch.setattr(
            hexapi, "issue", AsyncMock(side_effect=ProviderError("max_charge_exceeded"))
        )
        lookup = AsyncMock(
            return_value={
                "operation": {"status": provider_state, "custom_id": o["ref"]}
            }
        )
        if provider_state == "not_found":
            lookup.side_effect = ProviderError("operation_not_found")
        monkeypatch.setattr(hexapi, "operation", lookup)
        j = await one(d, jobs, jobs.c.kind == "issue")
        if provider_state == "failed":
            await work(d, j, None)
            await work(d, j, None)
            assert await balance(d, u.id) == 20000
            assert (
                await count(d, wallet_entries, wallet_entries.c.ref.like("refund:%"))
                == 1
            )
            assert (await one(d, orders)).status == "refunded"
            hexapi.issue.assert_awaited_once()
        else:
            with pytest.raises(ProviderError, match="max_charge_exceeded"):
                await work(d, j, None)
            assert await balance(d, u.id) == 7000
            assert (await one(d, orders)).status == "paid"


@pytest.mark.parametrize(
    "scenario", ["catchup", "already_renewed", "revoked", "missed_window"]
)
async def test_auto_renew_handles_outage_and_stale_consent(monkeypatch, scenario):
    from datetime import UTC, datetime

    from backend.automatic import configure, execute
    from backend.schema import wallet_entries
    from backend.wallet import balance

    end = now() + 10
    async with db.begin() as d:
        u = await chat_payments(d, monkeypatch)
        sid = await add(
            d, subs, uid=u.id, tid=1, remote="sub", status="active", end=end
        )
        await add(d, wallet_entries, uid=u.id, amount=50000, ref="sbp:fixture")
        await configure(d, u.id, sid, 13000, 1)
    actual_time = end + (7200 if scenario == "missed_window" else 1800)
    monkeypatch.setattr("backend.automatic.now", lambda: actual_time)
    monkeypatch.setattr("backend.workers.main.now", lambda: actual_time)
    server_end = end + 30 * 86400 if scenario == "already_renewed" else end
    monkeypatch.setattr(
        hexapi,
        "info",
        AsyncMock(
            return_value={
                "plan_uuid": "plan",
                "status": "active",
                "is_trial": False,
                "end_date": datetime.fromtimestamp(server_end, UTC).isoformat(),
            }
        ),
    )
    monkeypatch.setattr(hexapi, "quote", AsyncMock(return_value=100))
    await schedule()
    async with db.begin() as d:
        if scenario == "revoked":
            await configure(d, u.id, sid, 0, 1)
        j = await one(d, jobs, jobs.c.kind == "auto_renew")
        if scenario == "missed_window":
            assert j is None
            assert await balance(d, u.id) == 50000
            assert not await count(d, payments)
            return
        assert j is not None
        await execute(d, j)
        await execute(d, j)
        assert await balance(d, u.id) == (37000 if scenario == "catchup" else 50000)
        assert await count(d, payments) == int(scenario == "catchup")
        if scenario == "already_renewed":
            assert await one(d, jobs, jobs.c.key == "renew-sync:" + j.key)


@pytest.mark.parametrize("method", ["crypto", "sbp_link"])
async def test_mini_payment_request_and_private_status(monkeypatch, method):
    from backend.automatic import execute
    from backend.wallet import balance, issue_invoice, request_topup, review

    async with db.begin() as d:
        other = await chat_payments(d, monkeypatch)
        role = await add(d, roles, role="owner")
        await add(d, admins, uid=1, role_id=role, password="x", otp="x")
        u = await register(d, 123, "Mini fixture")
        private = await request_topup(d, other.id, 1000, method)
    async with client("mini") as c:
        assert (await c.post("/api/login", json={"data": signed()})).status_code == 200
        details = (await c.get("/api/me")).json()
        assert (
            details["can_pay"] and details["manual_crypto"] and details["sbp_enabled"]
        )
        assert {"stars", "lave", "usdt", "xrocket", "ton"} <= set(details["funding"])
        assert details["wallet"]["minimum"] == 10
        assert (await c.get(f"/api/topups/{private}")).status_code == 404
        assert (
            await c.post("/api/topups", json={"amount": 999, "method": method})
        ).status_code == 400
        assert (
            await c.post("/api/topups", json={"amount": 1000, "method": "wallet"})
        ).status_code == 422
        offer = (
            await c.post("/api/order?preview=true", json={"tid": 1, "method": "wallet"})
        ).json()
        body = dict(intent=offer["intent"], amount=offer["rub"] * 100, method=method)
        response = (await c.post("/api/topups", json=body)).json()
        assert (await c.post("/api/topups", json=body)).json() == response
        rid = response["id"]
        path = f"/api/topups/{rid}"
        assert not (await c.get(path)).json()["url"]
        async with db.begin() as d:
            await issue_invoice(d, 1, rid, "https://payments.invalid/private")
            assert await balance(d, u.id) == 0
        waiting = (await c.get(path)).json()
        assert (
            waiting["status"] == "pending"
            and waiting["url"] == "https://payments.invalid/private"
        )
        assert "ref" not in waiting and not waiting["purchase"]
        async with db.begin() as d:
            await review(d, 1, rid, True, "fixture-001", "")
            assert await balance(d, u.id) == 13000
        result = (await c.get(path)).json()
        assert (
            result["status"] == "approved"
            and result["url"] == ""
            and result["purchase"] == {"status": "queued"}
        )
        async with db.begin() as d:
            j = await one(d, jobs, jobs.c.kind == "finish_purchase")
            await execute(d, j)
            await execute(d, j)
            assert await balance(d, u.id) == 0
        done = (await c.get(path)).json()["purchase"]
        assert done["status"] == "paid" and done["ref"]
        assert (await c.get("/api/order/" + done["ref"])).json()["method"] == "wallet"


async def test_mini_payment_off_and_preferences(monkeypatch):
    async with db.begin() as d:
        await chat_payments(d, monkeypatch)
        cfg = await one(d, settings, settings.c.key == "rub_catalog")
        await edit(d, settings, cfg.id, value={**cfg.value, "bot": False})
    async with client("mini") as c:
        assert (await c.post("/api/login", json={"data": signed()})).status_code == 200
        p = (await c.get("/api/me")).json()
        assert not p["can_pay"] and not p["funding"]
        assert (await c.post("/api/topups", json={"amount": 1000})).status_code == 403
        assert (
            await c.post("/api/funding", json={"method": "stars", "rub": 10})
        ).status_code == 403
        assert (
            await c.post("/api/preferences?access_alerts=false", json={})
        ).status_code == 200
        user = (await c.get("/api/me")).json()["user"]
        assert (
            user["alerts"]
            and not user["access_alerts"]
            and user["traffic_alerts"]
            and not user["marketing"]
        )
        assert (
            await c.post("/api/preferences?blocked=false", json={})
        ).status_code == 400


async def test_bot_private_qr_is_same_link_edited_in_place(monkeypatch):
    from types import SimpleNamespace
    from unittest.mock import Mock

    from backend.connect import profile_links
    from bot import invites
    from bot.main import render

    monkeypatch.setenv("SBA_LINKS_SERVICE", "1")
    monkeypatch.setenv("SUBSCRIPTION_PUBLIC_ORIGIN", "https://connect.example.invalid")
    monkeypatch.setenv("SUBSCRIPTION_CONNECT_PAGE", "1")
    monkeypatch.setenv("SUBSCRIPTION_UPSTREAM_HOSTS", "provider.invalid")
    monkeypatch.setenv("SUBSCRIPTION_PROVIDER_IMPORT", "0")
    encrypted = seal("https://provider.invalid/sub/fixture")
    async with db.begin() as d:
        u = await setup(d, monkeypatch)
        sid = await add(
            d,
            subs,
            uid=u.id,
            tid=1,
            remote="fixture",
            status="active",
            end=now() + 3600,
            link=encrypted,
        )
        _, _, buttons = await page(d, u, f"sub:{sid}")
    expected = profile_links(sid, encrypted)[0]
    assert expected.startswith("https://connect.example.invalid/sub/")
    assert (
        next(b.copy_text.text for row in buttons for b in row if b.copy_text)
        == expected
    )
    encode = Mock(wraps=invites.qr_image)
    monkeypatch.setattr(invites, "qr_image", encode)
    editor = AsyncMock()
    msg = SimpleNamespace(
        bot=SimpleNamespace(id=89, edit_message_media=editor),
        chat=SimpleNamespace(id=u.tg),
        message_id=555,
    )
    user = SimpleNamespace(id=u.tg, first_name="Sample", username="test")
    await render(msg, user, f"subqr:{sid}", True)
    encode.assert_called_once_with(expected)
    params = editor.await_args.kwargs
    assert params["message_id"] == 555 and params["chat_id"] == u.tg
    media = params["media"]
    assert media.media.data.startswith(b"\x89PNG") and expected not in media.caption
    assert params["reply_markup"].inline_keyboard[0][0].callback_data == f"sub:{sid}"
    await render(msg, user, f"sub:{sid}", True)
    assert (
        editor.await_count == 2
        and isinstance(editor.await_args.kwargs["media"].media, type(media.media))
        is False
    )
    async with db.begin() as d:
        await edit(d, subs, sid, end=now() - 60)
    await render(msg, user, f"subqr:{sid}", True)
    assert (
        encode.call_count == 1
        and "Истекла" in editor.await_args.kwargs["media"].caption
    )


@pytest.mark.parametrize(
    "path", ["explicit", "full", "outage", "expired", "off", "free", "mismatch"]
)
async def test_gateway_notification_and_private_read_only_review(monkeypatch, path):
    from datetime import UTC, datetime
    from types import SimpleNamespace

    from backend.access import notice_key, report_denial
    from backend.workers.main import deliver, work

    end = now() + 86400
    async with db.begin() as d:
        u = await setup(d, monkeypatch)
        sid = await add(
            d,
            subs,
            uid=u.id,
            tid=1,
            remote="fixture",
            devices=1,
            status="active",
            end=end,
        )
        if path == "off":
            await edit(d, users, u.id, access_alerts=False)
    item = SimpleNamespace(
        id=sid, uid=u.id, end=end, days=30, alerts=True, access_alerts=path != "off"
    )
    key = notice_key(sid, end)
    await cache.delete(
        key,
        f"access-checks:{now() // 60}",
        f"throttle:access:{sid}:{end}:limit",
        f"send:{u.id}",
    )
    data = dict(
        subscription_id="fixture",
        status="active",
        end_date=datetime.fromtimestamp(end, UTC).isoformat(),
        devices=1,
        external_user_id=f"sba-{u.id}",
    )
    if path == "expired":
        data.update(
            status="expired",
            end_date=datetime.fromtimestamp(now() - 60, UTC).isoformat(),
        )
    if path == "mismatch":
        data.update(telegram_id=555)
    info = AsyncMock(return_value=data)
    if path == "outage":
        info.side_effect = ProviderError("upstream_unavailable")
    devices = AsyncMock(
        return_value=[]
        if path == "free"
        else [{"id": 9, "hwid": "private-hwid", "ip": "private-ip"}]
    )
    monkeypatch.setattr(hexapi, "info", info)
    monkeypatch.setattr(hexapi, "devices", devices)
    bot = SimpleNamespace(id=500, send_message=AsyncMock())
    reason = "limit" if path == "explicit" else "refused"
    for _ in range(2):
        await report_denial(item, reason)
    info.assert_not_called()
    async with db.begin() as d:
        if path != "explicit":
            assert await count(d, jobs, jobs.c.kind == "check_access") == 1
            j = await one(d, jobs, jobs.c.kind == "check_access")
            await work(d, j, bot)
            info.assert_awaited_once()
        if path == "off":
            assert await count(d, notes, notes.c.key.like("access:%")) == 0
        else:
            assert (
                await count(
                    d,
                    notes,
                    notes.c.uid == u.id,
                    notes.c.key.like("expire:%" if path == "expired" else "access:%"),
                )
                == 1
            )
            n = await one(
                d,
                notes,
                notes.c.key.like("expire:%" if path == "expired" else "access:%"),
            )
            job = await one(d, jobs, jobs.c.kind == "notify", jobs.c.target == n.id)
            await deliver(d, bot, job)
            await deliver(d, bot, job)
            bot.send_message.assert_awaited_once()
            args = bot.send_message.await_args
            text = args.args[1]
            assert "private" not in text and "403" not in text
            action = args.kwargs["reply_markup"].inline_keyboard[0][0].callback_data
            if path in ("full", "explicit"):
                assert action == f"devices:{sid}"
                assert await cache.get(key) == ("full" if path == "full" else "limit")
            elif path == "expired":
                assert (await one(d, subs, subs.c.id == sid)).status == "expired"
                devices.assert_not_called()
            else:
                assert action == f"diagnose:{sid}"
                assert "лимит" not in text.lower()
    await cache.delete(key, f"send:{u.id}")


async def test_device_removal_or_fresh_slots_cancel_obsolete_limit_warning(monkeypatch):
    from types import SimpleNamespace

    from backend.access import notice_key, recent_notices, report_denial
    from backend.devices import list_devices, remove_device
    from backend.workers.main import deliver

    end = now() + 7499
    async with db.begin() as d:
        u = await setup(d, monkeypatch)
        sid = await add(
            d,
            subs,
            uid=u.id,
            tid=1,
            remote="fixture",
            devices=2,
            status="active",
            end=end,
        )
    key = notice_key(sid, end)
    await cache.delete(key, f"throttle:access:{sid}:{end}:limit", f"send:{u.id}")
    await report_denial(
        SimpleNamespace(id=sid, uid=u.id, end=end, access_alerts=True), "limit"
    )
    bot = SimpleNamespace(id=500, send_message=AsyncMock())
    async with db.begin() as d:
        sub = await one(d, subs, subs.c.id == sid)
        assert sid in await recent_notices([sub])
        n = await one(d, notes, notes.c.key.like("access:%"))
        j = await one(d, jobs, jobs.c.kind == "notify", jobs.c.target == n.id)
        monkeypatch.setattr(hexapi, "remove", AsyncMock())
        monkeypatch.setattr(hexapi, "devices", AsyncMock(return_value=[{"id": 1}]))
        await remove_device(d, sub, 2)
        assert not await recent_notices([sub])
        await deliver(d, bot, j)
        from backend.access import REASONS, remember_slots

        await remember_slots(sub, 2)
        assert (await recent_notices([sub], include_slots=True))[sid] == REASONS["full"]
        assert not await recent_notices([sub])
        await remember_slots(sub, 1)
        assert not await recent_notices([sub], include_slots=True)
        bot.send_message.assert_not_awaited()
        for value in ("full", "limit", "refused", "hwid"):
            await cache.set(key, value, ex=30)
            await list_devices(d, sub)
            assert await cache.get(key) == (
                None if value in ("full", "limit") else value
            )
        await cache.delete(key)


async def test_subscription_alerts_rechecked_before_send(monkeypatch):
    from types import SimpleNamespace

    from backend.core import notify
    from backend.operations import quota
    from backend.workers.main import deliver

    bot = SimpleNamespace(id=500, send_message=AsyncMock())
    end = now() + 17000
    async with db.begin() as d:
        u = await setup(d, monkeypatch)
        sid = await add(
            d,
            subs,
            uid=u.id,
            tid=1,
            remote="fixture",
            devices=2,
            status="active",
            end=end,
            traffic_cap=10 * 2**30,
            used=9 * 2**30,
        )
        await quota(d, await one(d, subs, subs.c.id == sid))
        await notify(d, u.id, f"expire:{sid}:{end}:1", "old")
        await edit(d, users, u.id, traffic_alerts=False, alerts=False)

        async def send():
            for kind in ("quota:", "expire:"):
                n = await one(d, notes, notes.c.key.like(kind + "%"))
                j = await one(d, jobs, jobs.c.kind == "notify", jobs.c.target == n.id)
                await deliver(d, bot, j)
                bot.send_message.assert_not_awaited()

        await send()
        await edit(d, users, u.id, traffic_alerts=True, alerts=True)
        await edit(d, subs, sid, end=end + 30 * 86400, traffic_cap=20 * 2**30)
        await send()


async def test_mini_incorrect_exchange_rate_disables_only_fx_payment(monkeypatch):
    async with db.begin() as d:
        await chat_payments(d, monkeypatch)
        await add(d, roles, role="owner")
    try:
        async with client("mini") as c:
            assert (
                await c.post("/api/login", json={"data": signed()})
            ).status_code == 200
            for raw in (
                "{",
                "null",
                json.dumps(dict(rate="0", updated=now())),
                json.dumps(dict(rate="NaN", updated=now())),
                json.dumps(dict(rate="88", updated=now() - 86400)),
            ):
                await cache.set("usd:rub", raw, ex=60)
                me = await c.get("/api/me")
                assert me.status_code == 200, me.text
                assert (
                    me.json()["funding"] == ["stars"]
                    and me.json()["wallet"]["fx"] is None
                )
                assert (
                    await c.post("/api/funding", json=dict(method="usdt", rub=10))
                ).status_code == 400
    finally:
        await cache.delete("usd:rub")


async def test_branded_link_recovers_after_device_removal_and_renewal(monkeypatch):
    """Signed SbaVPN URL, real cache + queue, private worker and owner account."""
    from datetime import UTC, datetime

    from fastapi import Response

    from backend.access import notice_key, slots_key
    from backend.connect import profile_links
    from backend.gateway import app as gateway
    from backend.workers.main import work

    origin = "https://sub.example.invalid"
    for key, value in dict(
        SUBSCRIPTION_CONNECT_PAGE="1",
        SBA_LINKS_SERVICE="1",
        SUBSCRIPTION_PROVIDER_IMPORT="0",
        SUBSCRIPTION_PUBLIC_ORIGIN=origin,
        SUBSCRIPTION_UPSTREAM_HOSTS="provider.example.invalid",
    ).items():
        monkeypatch.setenv(key, value)
    raw = "https://provider.example.invalid/sub/private-test-only"
    encrypted = seal(raw)
    end = now() + 98655
    async with db.begin() as d:
        u = await setup(d, monkeypatch)
        sid = await add(
            d,
            subs,
            uid=u.id,
            tid=1,
            remote="fixture",
            devices=1,
            status="active",
            end=end,
            link=encrypted,
        )
    await cache.delete(
        notice_key(sid, end), slots_key(sid, end), f"access-checks:{now() // 60}"
    )
    url = profile_links(sid, encrypted)[0]
    assert url.startswith(origin + f"/sub/{sid}-")
    info = AsyncMock(
        return_value=dict(
            subscription_id="fixture",
            devices=1,
            status="active",
            telegram_id=u.tg,
            external_user_id=f"sba-{u.id}",
            plan_uuid="plan",
            end_date=datetime.fromtimestamp(end, UTC).isoformat(),
        )
    )
    remove = AsyncMock()
    monkeypatch.setattr(hexapi, "info", info)
    monkeypatch.setattr(
        hexapi, "devices", AsyncMock(return_value=[dict(id=123, name="Test")])
    )
    monkeypatch.setattr(hexapi, "remove", remove)
    partner = AsyncMock(
        side_effect=[Response(status_code=403), Response(b"ok"), Response(b"updated")]
    )
    monkeypatch.setattr("backend.connect.forward", partner)
    browser = {"accept": "text/html", "user-agent": "Mozilla/5.0"}
    device = {"user-agent": "Happ/4", "x-hwid": "test-only"}
    async with (
        httpx.AsyncClient(transport=httpx.ASGITransport(app=gateway)) as public,
        client() as owner,
    ):
        assert (
            await owner.post("/api/login", json={"data": await code_for(u.id)})
        ).status_code == 200
        first = await public.get(url, headers=browser)
        assert url in first.text and raw not in first.text
        denied = await public.get(url, headers=device)
        assert (
            denied.status_code == 403 and denied.headers["profile-web-page-url"] == url
        )
        info.assert_not_called()
        async with db.begin() as d:
            await work(d, await one(d, jobs, jobs.c.kind == "check_access"), None)
        blocked = await public.get(url, headers=browser)
        assert (
            "Лимит устройств" in blocked.text
            and "Управлять устройствами" in blocked.text
        )
        assert (
            url not in blocked.text
            and raw not in blocked.text
            and "happ://" not in blocked.text
        )
        assert (await public.get(url, headers=device)).content == b"ok"
        before = (await owner.get("/api/me")).json()["subscriptions"][0]
        assert before["link"] == url and "Все места заняты" in before["access_notice"]
        assert (
            await owner.post(f"/api/sub/{sid}/remove?device=123")
        ).status_code == 200
        remove.assert_awaited_once_with("fixture", 123)
        assert not (await owner.get("/api/me")).json()["subscriptions"][0][
            "access_notice"
        ]
        assert url in (await public.get(url, headers=browser)).text
        async with db.begin() as d:
            await edit(d, subs, sid, end=now() - 60)
        expired = await public.get(url, headers=browser)
        assert (
            "Подписка истекла" in expired.text and f"start=renew_{sid}" in expired.text
        )
        assert "happ://" not in expired.text and url not in expired.text
        assert (await public.get(url, headers=device)).status_code == 404
        assert partner.await_count == 2
        async with db.begin() as d:
            await edit(d, subs, sid, end=end + 86400)
        renewed = await public.get(url, headers=device)
        assert (
            renewed.content == b"updated"
            and renewed.headers["profile-web-page-url"] == url
        )
        async with db.begin() as d:
            await edit(d, users, u.id, blocked=True)
        hidden = await public.get(url, headers=browser)
        assert hidden.status_code == 404 and "SbaVPN" not in hidden.text
        assert partner.await_count == 3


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
