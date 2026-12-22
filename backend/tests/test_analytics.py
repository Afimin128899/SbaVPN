"""Exercise the owner entry point against the migrated PostgreSQL schema."""

from datetime import UTC, datetime
from uuid import uuid4

import httpx
import pytest
import pytest_asyncio
from fastapi import Response
from sqlalchemy import insert, text

from backend import analytics as service
from backend.analytics import DAY
from backend.api import app
from backend.auth import session
from backend.core import cache, db, env, now, register
from backend.schema import (
    admins,
    events,
    fund_rewards,
    orders,
    payments,
    refs,
    rewards,
    roles,
    subs,
    tariffs,
    traffic_sales,
    visits,
    wallet_entries,
)


@pytest_asyncio.fixture
async def isolated():
    assert env("APP_ENV") == "test" and db.url.database == "sba_test"
    await cache.delete("usd:rub", "balance")
    async with db.begin() as d:
        await d.execute(
            text(
                "TRUNCATE users, tariffs, admin_roles, settings, background_jobs RESTART IDENTITY CASCADE"
            )
        )
    yield
    await cache.delete("usd:rub", "balance")
    await db.dispose()
    await cache.aclose()
    await cache.connection_pool.disconnect()


async def add(d, table, **values):
    return await d.scalar(
        insert(table).values(**{"created": now(), **values}).returning(table.c.id)
    )


def client(token, channel="admin"):
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="https://" + env("DOMAIN"),
        headers={
            "X-Sba": channel,
            "X-Real-IP": uuid4().hex,
            "Origin": "https://" + env("DOMAIN"),
        },
        cookies={"__Host-sba" + channel: token},
    )


async def authorize(d, role):
    user = await register(d, 90 if role == "owner" else 91, role)
    rid = await add(d, roles, role=role)
    await add(d, admins, uid=user.id, role_id=rid, password="unused", otp="unused")
    response = Response()
    await session(d, response, user.id, "admin")
    return user, response.headers["set-cookie"].split(";", 1)[0].split("=", 1)[1]


@pytest.mark.asyncio
async def test_real_reports(monkeypatch, isolated):
    today = now() // DAY * DAY
    as_of = today + 3600
    monkeypatch.setattr(service, "now", lambda: as_of)
    monkeypatch.setenv("VPN_API_KEY", "")
    monkeypatch.setenv("HEXPARTNERS_API_KEY", "")
    await cache.set("usd:rub", f'{{"rate":"90","date":"test","updated":{as_of}}}')
    await cache.set("balance", "5.00")

    async with db.begin() as d:
        owner, owner_token = await authorize(d, "owner")
        _, support_token = await authorize(d, "support")
        buyer = await register(d, 93, "buyer")
        prior_buyer = await register(d, 94, "already bought")
        tid = await add(d, tariffs, name="30 дней", plan="term")
        sid = await add(
            d,
            subs,
            uid=buyer.id,
            tid=tid,
            remote="vpn",
            status="active",
            end=today + 30 * DAY,
        )
        for channel, ts in (
            ("bot", today - DAY + 1),
            ("site", today - DAY + 5),
            ("site", today + 500),
        ):
            await add(
                d,
                visits,
                uid=buyer.id,
                channel=channel,
                day=ts // DAY,
                created=ts,
                hits=20,
            )

        async def sale(
            ts,
            *,
            who=buyer.id,
            method="wallet",
            currency="RUB",
            amount=19900,
            cost=100,
            fee=0,
            status="issued",
            trial=False,
            test=False,
            actual=True,
            renewal=None,
            duplicate=False,
        ):
            oid = await add(
                d,
                orders,
                uid=who,
                tid=tid,
                ref=uuid4().hex,
                method=method,
                amount=amount,
                currency=currency,
                status=status,
                renew=renewal,
                cost=cost,
                snapshot={"trial": trial, "vpn_request": {"sandbox": test}},
            )
            if amount:
                await add(
                    d,
                    payments,
                    oid=oid,
                    charge=uuid4().hex,
                    amount=amount,
                    fee=fee,
                    currency=currency,
                    created=ts - 10,
                )
            if status == "issued":
                await add(d, events, oid=oid, event="issued", created=ts)
                if duplicate:
                    await add(d, events, oid=oid, event="issued", created=ts + 3)
                if actual:
                    await add(d, events, oid=oid, event="vpn_charge", created=ts)
            return oid

        # Period bound excludes the old sale, but forecast uses historical operations.
        await sale(today - 10 * DAY, who=prior_buyer.id, cost=300)
        await sale(today - DAY + 20, trial=True, amount=0, cost=0, actual=False)
        await sale(
            today - DAY + 25,
            trial=True,
            amount=0,
            cost=0,
            actual=False,
            who=prior_buyer.id,
        )
        sold = await sale(today - DAY + 30, duplicate=True)
        await sale(today - DAY + 31, status="paid")
        await sale(today - DAY + 32, status="refunded")
        await sale(today - DAY + 35, test=True, cost=8000)
        await sale(
            today - DAY + 37,
            renewal=sid,
            method="stars",
            currency="XTR",
            amount=100,
            fee=None,
            actual=False,
        )
        await sale(today + 3700)  # future in frozen test clock
        await add(
            d,
            traffic_sales,
            uid=buyer.id,
            sid=sid,
            ref="pack",
            remote="vpn",
            status="issued",
            settled=today - DAY + 50,
            gb=5,
            amount=5000,
            cost=10,
        )
        await add(
            d,
            traffic_sales,
            uid=buyer.id,
            sid=sid,
            ref="upgrade",
            remote="vpn",
            upgrade_tid=tid,
            status="issued",
            settled=today - DAY + 55,
            amount=4000,
            cost=10,
        )
        oid = await add(
            d,
            orders,
            uid=buyer.id,
            tid=None,
            ref="fund-id",
            method="xrocket",
            currency="USDT",
            amount=5000,
            status="credited",
        )
        await add(
            d,
            payments,
            oid=oid,
            charge="fund-charge",
            currency="USDT",
            amount=5000,
            created=today - DAY + 65,
            fee=0,
        )
        dep = await add(
            d,
            wallet_entries,
            uid=buyer.id,
            amount=10000,
            ref="fund:fund-id",
            created=today - DAY + 65,
        )
        for ref, amount in (
            ("sbp:abc", 25000),
            ("crypto:abc", 15000),
            ("welcome:1", 500),
            ("refund:abc", 777),
            ("pack-refund:abc", 111),
        ):
            await add(
                d,
                wallet_entries,
                uid=buyer.id,
                amount=amount,
                ref=ref,
                created=today - DAY + 70,
            )
        await add(d, refs, uid=buyer.id, parent=owner.id, created=today - DAY + 2)
        await add(
            d,
            rewards,
            uid=owner.id,
            oid=sold,
            amount=1000,
            rub_kopecks=950,
            created=today - DAY + 75,
        )
        await add(
            d,
            fund_rewards,
            uid=owner.id,
            source=dep,
            commission=2000,
            first_bonus=1000,
            created=today - DAY + 80,
        )

    async with client("not-a-session") as c:
        assert (await c.get("/api/admin/analytics")).status_code == 401
    async with client(support_token) as c:
        assert (await c.get("/api/admin/analytics")).status_code == 403
    async with client(owner_token) as c:
        csv_response = await c.get("/api/admin/analytics.csv", params={"days": 7})
        assert csv_response.status_code == 200
        assert "text/csv" in csv_response.headers["content-type"]
        assert "attachment" in csv_response.headers["content-disposition"]
        assert "Дата (UTC)" in csv_response.text
        invalid = await c.get("/api/admin/analytics", params={"days": 120})
        assert invalid.status_code == 400
        response = await c.get("/api/admin/analytics", params={"days": 7})
        assert response.status_code == 200, response.text
        result = response.json()
        assert result["registered_users"] == 4
        stats = result["total"]
        assert (stats["trials"], stats["converted"]) == (2, 1)
        assert (stats["visitors"], stats["purchases"], stats["renewals"]) == (1, 1, 1)
        assert (stats["traffic"], stats["upgrades"]) == (1, 1)
        assert (
            sum(d["visitors"] for d in result["series"]) == 2
        )  # unique across channels/days
        assert len(result["series"]) == 7
        assert stats["topups"] == {
            m: {"count": 1, "amount_kopecks": n}
            for m, n in (("sbp", 25000), ("crypto", 15000), ("xrocket", 10000))
        }
        assert stats["revenue"]["RUB"] == dict(
            sales=3,
            gross_minor=28900,
            fee_minor=0,
            fees_unknown=0,
            cogs_usd_cent=120,
            cogs_known_usd_cent=120,
            costs_unknown=0,
            margin_estimate_minor=18100,
        )
        assert stats["revenue"]["XTR"]["margin_estimate_minor"] is None
        assert stats["revenue"]["XTR"]["costs_unknown"] == 1
        assert stats["revenue"]["XTR"]["fees_unknown"] == 1
        assert (
            stats["referrals"],
            stats["referral_commission"],
            stats["referral_bonus"],
        ) == (1, 2950, 1000)
        assert result["forecast"] == dict(
            balance_usd_cent=500,
            observed_days=10,
            observed_spend_usd_cent=420,
            estimated_days_left=11,
            additional_7d_usd_cent=0,
            additional_30d_usd_cent=760,
        )
        previous = datetime.fromtimestamp(today - DAY, UTC).date().isoformat()
        params = dict(start=previous, end=previous)
        selected = (await c.get("/api/admin/analytics", params=params)).json()
        assert len(selected["series"]) == 1 and selected["total"]["registrations"] == 0
        assert selected["total"]["visitors"] == 1
        await cache.delete("usd:rub", "balance")
        fresh = (await c.get("/api/admin/analytics", params=params)).json()
        assert fresh["total"]["revenue"]["RUB"]["margin_estimate_minor"] is None
        assert fresh["forecast"]["balance_usd_cent"] is None


def signed_start(tg, payload):
    import hmac
    import json
    from urllib.parse import urlencode

    data = {
        "auth_date": str(now()),
        "query_id": uuid4().hex,
        "user": json.dumps({"id": tg, "first_name": "Test"}),
        "start_param": payload,
    }
    key = hmac.digest(b"WebAppData", env("BOT_TOKEN").encode(), "sha256")
    data["hash"] = hmac.new(
        key, "\n".join(f"{k}={v}" for k, v in sorted(data.items())).encode(), "sha256"
    ).hexdigest()
    return urlencode(data)


@pytest.mark.asyncio
async def test_campaign_links_and_cohorts(monkeypatch, isolated):
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    from sqlalchemy import func, select

    from backend.schema import campaign_starts, users
    from bot.main import msg

    actual = now()
    monkeypatch.setattr(service, "now", lambda: actual + 60)
    await cache.set("usd:rub", f'{{"rate":"90","date":"test","updated":{actual}}}')
    async with db.begin() as d:
        owner, owner_token = await authorize(d, "owner")
        _, support_token = await authorize(d, "support")
        await register(d, 104, "existing visitor")
        tid = await add(d, tariffs, name="30 дней", plan="term")

    body = {"name": "Канал", "source": "Реклама", "budget_kopecks": 150000}
    async with client(support_token) as c:
        assert (await c.get("/api/admin/campaigns")).status_code == 403
        assert (await c.post("/api/admin/campaigns", json=body)).status_code == 403
    async with client(owner_token) as c:
        first = (await c.post("/api/admin/campaigns", json=body)).json()
        second = (
            await c.post(
                "/api/admin/campaigns", json={"name": "Реклама Б", "source": "Сайт"}
            )
        ).json()
        assert (
            first["link"]
            == f"https://t.me/{env('BOT_USERNAME')}?start=ad_{first['code']}"
        )
        assert first["code"] != second["code"]
        assert first["budget_kopecks"] == 150000 and second["budget_kopecks"] is None

    async def open_bot(tg, payload):
        # Exercise the bot's real /start route without contacting Telegram.
        await cache.delete(f"click:{tg}")
        m = SimpleNamespace(
            from_user=SimpleNamespace(id=tg, first_name="New user", username="test"),
            text="/start " + payload,
            chat=SimpleNamespace(type="private"),
            bot=SimpleNamespace(id=12345),
            answer_photo=AsyncMock(),
            answer=AsyncMock(),
        )
        await msg(m)
        m.answer_photo.assert_awaited_once()

    async def open_mini(tg, payload):
        async with client("", "mini") as c:
            r = await c.post("/api/login", json={"data": signed_start(tg, payload)})
            assert r.status_code == 200, r.text

    first_payload = "ad_" + first["code"]
    second_payload = "ad_" + second["code"]
    await open_bot(101, first_payload)
    await open_bot(101, first_payload)
    await open_mini(101, second_payload)  # same account cannot be re-attributed
    await open_mini(102, second_payload)
    await open_mini(
        104, first_payload
    )  # existing account contributes only unique start
    await open_bot(103, "ref_" + owner.invite)  # ordinary referral keeps working

    async with db.begin() as d:
        buyer = await d.scalar(select(users.c.id).where(users.c.tg == 101))
        assert await d.scalar(select(func.count()).select_from(refs)) == 1
        assert await d.scalar(select(func.count()).select_from(campaign_starts)) == 4
        for is_trial, charge in ((True, 0), (False, 25000), (False, 15000)):
            oid = await add(
                d,
                orders,
                uid=buyer,
                tid=tid,
                ref=uuid4().hex,
                method="wallet",
                amount=charge,
                currency="RUB",
                status="issued",
                cost=100 if charge else 0,
                snapshot={"trial": is_trial, "vpn_request": {"sandbox": False}},
            )
            if charge:
                await add(
                    d,
                    payments,
                    oid=oid,
                    charge=uuid4().hex,
                    amount=charge,
                    currency="RUB",
                    fee=0,
                )
                await add(d, events, oid=oid, event="vpn_charge")
            await add(d, events, oid=oid, event="issued")

    async with client(owner_token) as c:
        today = datetime.fromtimestamp(now(), UTC).date().isoformat()
        update = dict(id=first["id"], day=today, kopecks=5000)
        assert (
            await c.post("/api/admin/campaigns/spend", json=update)
        ).status_code == 200
        assert (
            await c.post(
                "/api/admin/campaigns/spend", json={**update, "kopecks": 10000}
            )
        ).status_code == 200
        assert (
            await c.post(
                "/api/admin/campaigns/spend", json={**update, "day": "2010-01-01"}
            )
        ).status_code == 400
        assert (
            await c.post(
                "/api/admin/campaigns/status",
                json={"id": first["id"], "enabled": False},
            )
        ).status_code == 200
        await open_bot(
            106, first_payload
        )  # disabled links do not attribute new visitors
        r = await c.get("/api/admin/campaigns")
        assert r.status_code == 200, r.text
        by_id = {c["id"]: c for c in r.json()["campaigns"]}
        a, b = by_id[first["id"]], by_id[second["id"]]
        assert (
            a["starts"],
            a["registrations"],
            a["trials"],
            a["buyers"],
            a["trial_buyers"],
        ) == (2, 1, 1, 1, 1)
        assert (a["spend"], a["cac_kopecks"], a["roi_bp"]) == (10000, 10000, 12000)
        assert a["budget_kopecks"] == 150000
        assert a["revenue"]["RUB"]["gross_minor"] == 40000
        assert not a["enabled"]
        assert (b["starts"], b["registrations"], b["buyers"]) == (2, 1, 0)
        assert b["spend"] is None and b["roi_bp"] is None
