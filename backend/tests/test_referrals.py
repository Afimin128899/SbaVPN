"""Local integration tests with an isolated database and no Telegram sends."""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import pytest
import pytest_asyncio
from fastapi import HTTPException
from sqlalchemy.ext.asyncio import create_async_engine

from backend.admin import Action
from backend.admin import apply_action as act
from backend.api import app
from backend.auth import connection, current
from backend.core import add, cache, count, edit, now, one
from backend.referrals import referral_info, request_payout, review_payout
from backend.sales import reward
from backend.schema import (
    admins,
    md,
    messages,
    notes,
    orders,
    payments,
    payouts,
    refs,
    rewards,
    roles,
    settings,
    tariffs,
    tickets,
    users,
)
from backend.workers.main import work


@pytest_asyncio.fixture
async def referral_db(monkeypatch):
    engine = create_async_engine("sqlite+aiosqlite://")
    monkeypatch.setenv("DOMAIN", "test.local")
    monkeypatch.setenv("BOT_USERNAME", "TestBot")
    monkeypatch.setattr(cache, "incr", AsyncMock(return_value=2))
    monkeypatch.setattr(cache, "get", AsyncMock(return_value=None))
    try:
        async with engine.begin() as d:
            await d.run_sync(md.create_all)
            for i in range(1, 5):
                await add(d, users, tg=i, invite=str(i), bonus=900000 if i == 1 else 0)
            for name, uid in (("owner", 3), ("support", 4)):
                role = await add(d, roles, role=name)
                await add(
                    d, admins, uid=uid, role_id=role, password="unused", otp="unused"
                )
            await add(d, refs, uid=2, parent=1)
            await add(d, tariffs, plan="plan", name="Test")
            await add(
                d, settings, key="referral", value={"percent": 10, "currency": "RUB"}
            )
            yield d
    finally:
        await engine.dispose()


async def earn(d, n, currency="RUB", status="issued", paid=True):
    ref = str(await count(d, orders))
    oid = await add(
        d,
        orders,
        ref=ref,
        uid=2,
        tid=1,
        amount=n,
        currency=currency,
        method="wallet" if currency == "RUB" else "stars",
        status=status,
    )
    if paid:
        await add(d, payments, oid=oid, charge=ref, amount=n, currency=currency)
    o = await one(d, orders, orders.c.id == oid)
    await reward(d, o)
    await reward(d, o)
    return await one(d, rewards, rewards.c.oid == oid)


async def release(d, r):
    job = SimpleNamespace(kind="release", target=r.id)
    await work(d, job, None)
    await work(d, job, None)


@pytest.mark.asyncio
async def test_separate_rub_rewards_and_holds(referral_db):
    d = referral_db
    assert not await earn(d, 1_000_000, paid=False)
    assert not await earn(d, 1_000_000, status="pending")
    assert not await earn(d, 1_000_000, currency="XTR")
    await edit(d, settings, 1, value={"currency": "XTR", "percent": 10, "first": 5})
    stars = await earn(d, 600, currency="XTR")
    assert stars.rub_kopecks == 0 and stars.amount == 60
    await release(d, stars)
    assert (await referral_info(d, 1))["available"] == 0
    await edit(
        d,
        settings,
        1,
        value={"currency": "RUB", "percent": 10, "fixed": 7, "hold": 1, "limit": 2},
    )
    r = await earn(d, 499_999)
    assert r.rub_kopecks == 49_999 and r.amount == 7
    await release(d, r)
    info = await referral_info(d, 1)
    assert info["pending"] == 49_999 and info["available"] == 0
    assert info["minimum"] == 50_000 and info["percent"] == 10 and info["hold"] == 1
    await edit(d, rewards, r.id, release=now() - 10)
    await release(d, r)
    assert (await one(d, users, users.c.id == 1)).bonus == 900_067
    assert (await referral_info(d, 1))["available"] == 49_999
    assert not await earn(d, 500_000)  # configured reward count reached
    with pytest.raises(HTTPException, match="500"):
        await request_payout(d, 1, "sbp")
    assert not await count(d, tickets)


@pytest.mark.asyncio
async def test_manual_payout_api(referral_db, monkeypatch):
    d = referral_db
    await release(d, await earn(d, 500_000))
    # The real TOTP transaction is covered in PostgreSQL by test_security.
    monkeypatch.setattr("backend.admin.admin_step_up", AsyncMock())

    async def get_db():
        async with d.begin_nested():
            yield d

    who = [1]

    async def get_user():
        u = await one(d, users, users.c.id == who[0])
        return SimpleNamespace(**u, channel="site" if who[0] == 1 else "admin")

    app.dependency_overrides[connection] = get_db
    app.dependency_overrides[current] = get_user
    try:
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="https://test.local",
            headers={"Origin": "https://test.local", "X-Sba": "site"},
        ) as client:
            for body in ({}, {"method": "wire"}, {"method": "sbp", "uid": 2}):
                assert (await client.post("/api/payout", json=body)).status_code == 422
            stale = await client.post(
                "/api/payout", json={"method": "sbp", "expected": 52000}
            )
            assert stale.status_code == 409
            sbp = {"method": "sbp", "expected": 50_000}
            ticket = (await client.post("/api/payout", json=sbp)).json()
            assert isinstance(ticket, int)
            assert (await client.post("/api/payout", json=sbp)).json() == ticket
            assert await count(d, tickets) == await count(d, payouts) == 1
            assert await count(d, notes, notes.c.uid == 3) == 1
            assert not await count(d, notes, notes.c.uid == 4)
            assert "СБП" in (await one(d, messages, messages.c.ticket == ticket)).body
            assert (
                await client.post(f"/api/tickets/{ticket}/close", json={})
            ).status_code == 409
            with pytest.raises(HTTPException, match="Свои"):
                await review_payout(d, 1, ticket, True)
            info = await referral_info(d, 1)
            assert info["ticket"] == ticket and info["reserved"] == 50_000
            assert info["available"] == 0 and info["method"] == "sbp"
            crypto = {"method": "crypto"}
            assert (await client.post("/api/payout", json=crypto)).status_code == 409
            reject = "/api/admin/action/payout_reject"
            mark_paid = "/api/admin/action/payout_paid"
            who[0] = 4
            assert (await client.post(reject, json={"id": ticket})).status_code == 403
            who[0] = 3
            assert (await client.post(reject, json={"id": ticket})).json() == {
                "status": "rejected"
            }
            assert (await referral_info(d, 1))["available"] == 50_000
            who[0] = 1
            new_ticket = (await client.post("/api/payout", json=crypto)).json()
            assert isinstance(new_ticket, int) and new_ticket != ticket
            who[0] = 3
            assert (await client.post(mark_paid, json={"id": new_ticket})).json() == {
                "status": "paid"
            }
            assert (
                await client.post(reject, json={"id": new_ticket})
            ).status_code == 409
            assert (await referral_info(d, 1))["available"] == 0
            assert (await one(d, users, users.c.id == 1)).bonus == 900000
            assert not await count(d, tickets, ~tickets.c.closed)
    finally:
        app.dependency_overrides.pop(connection, None)
        app.dependency_overrides.pop(current, None)


@pytest.mark.asyncio
async def test_invalid_rate_and_missing_reviewer(referral_db):
    d = referral_db
    owner = await one(d, users, users.c.id == 3)
    for value in (True, -1, 101, 2.5):
        cfg = {"currency": "RUB", "percent": value}
        with pytest.raises(HTTPException):
            await act("referral", Action(data=cfg), d, owner)
        await edit(d, settings, 1, value=cfg)
        assert not await earn(d, 1_000_000)
        assert not (await referral_info(d, 1))["percent"]
    await act("referral", Action(data={"currency": "RUB", "percent": 100}), d, owner)
    await release(d, await earn(d, 50000))
    await edit(d, users, owner.id, blocked=True)
    with pytest.raises(HTTPException, match="оператора"):
        await request_payout(d, 1, "crypto")
    assert not await count(d, tickets)
    assert (await referral_info(d, 1))["available"] == 50000
