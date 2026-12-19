import pytest
from sqlalchemy.ext.asyncio import create_async_engine

from backend.core import add
from backend.schema import md, users


def test_offer_actions_require_step_up():
    from backend.security import sensitive_action

    assert sensitive_action("personal_offer", {"percent": 10})
    assert sensitive_action("offer_settings", {"enabled": False})


@pytest.mark.asyncio
async def test_manual_offer_reuses_active_offer_and_rounds_rubles():
    from backend.offers import discount_price, issue

    engine = create_async_engine("sqlite+aiosqlite://")
    try:
        async with engine.begin() as d:
            await d.run_sync(md.create_all)
            uid = await add(d, users, tg=42, invite="offer-test")
            first = await issue(d, uid, 10)
            second = await issue(d, uid, 15)
            assert first.id == second.id
            assert first.percent == 10
            assert first.expires - first.created == 86400
            assert discount_price(13900, 10) == 12500
            assert discount_price(13900, 15) == 11800
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_processed_users_do_not_starve_next_inactive_user(monkeypatch):
    from unittest.mock import AsyncMock

    from backend import offers
    from backend.schema import notes, visits

    engine = create_async_engine("sqlite+aiosqlite://")
    try:
        async with engine.begin() as d:
            await d.run_sync(md.create_all)
            ids = [await add(d, users, tg=i, invite=f"batch-{i}", marketing=True) for i in range(1, 102)]
            await d.execute(users.update().values(created=1))
            for uid in ids:
                await d.execute(visits.insert().values(created=200 if uid == ids[-1] else 100,
                                                      uid=uid, channel="bot", day=0, hits=1))
            for uid in ids[:-1]:
                await add(d, notes, uid=uid, key=f"offer-inactive:{uid}:100", body="", sent=True)
            monkeypatch.setattr(offers, "now", lambda: 10 * 86400)
            notify = AsyncMock()
            monkeypatch.setattr(offers, "notify", notify)
            await offers.schedule(d)
            notify.assert_awaited_once()
            assert notify.await_args.args[1] == ids[-1]
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_personal_offer_delivery_has_expiry_and_action(monkeypatch):
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    from backend.core import one
    from backend.offers import issue
    from backend.schema import notes
    from backend.workers import main

    engine = create_async_engine("sqlite+aiosqlite://")
    try:
        async with engine.begin() as d:
            await d.run_sync(md.create_all)
            uid = await add(d, users, tg=42, invite="delivery", marketing=True)
            offer = await issue(d, uid, 15)
            nid = await add(d, notes, uid=uid, key=f"personal-offer:{offer.id}", body="old")

            async def icons(rows, send):
                await send(rows, False)

            monkeypatch.setattr(main.cache, "get", AsyncMock(return_value=None))
            monkeypatch.setattr(main.cache, "set", AsyncMock(return_value=True))
            monkeypatch.setattr(main.icons, "with_icons", icons)
            bot = SimpleNamespace(id=1, send_message=AsyncMock())
            await main.deliver(d, bot, SimpleNamespace(kind="notify", target=nid))
            call = bot.send_message.await_args
            assert "15%" in call.args[1] and "действует до" in call.args[1]
            assert call.kwargs["reply_markup"].inline_keyboard[0][0].callback_data == "buy"
            assert (await one(d, notes, notes.c.id == nid)).sent
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_automatic_offers_can_be_disabled():
    from backend.core import count
    from backend.offers import schedule
    from backend.schema import promos, settings

    engine = create_async_engine("sqlite+aiosqlite://")
    try:
        async with engine.begin() as d:
            await d.run_sync(md.create_all)
            await add(d, users, tg=42, invite="disabled", marketing=True)
            await d.execute(users.update().values(created=1))
            await add(d, settings, key="offer_settings", value={"enabled": False})
            await schedule(d)
            assert await count(d, promos) == 0
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_checkout_consumes_offer_and_replay_does_not_debit_twice(monkeypatch):
    from unittest.mock import AsyncMock

    from backend import automatic, sales
    from backend.offers import active, issue
    from backend.schema import tariffs, wallet_entries
    from backend.wallet import balance

    engine = create_async_engine("sqlite+aiosqlite://")
    try:
        async with engine.begin() as d:
            await d.run_sync(md.create_all)
            uid = await add(d, users, tg=42, invite="checkout")
            tid = await add(d, tariffs, plan="monthly", name="Месяц", days=30,
                            devices=2, enabled=True, prices={"wallet": 13900}, cost=100)
            await add(d, wallet_entries, uid=uid, amount=20000, ref="test-credit")
            await issue(d, uid, 10)
            monkeypatch.setattr(sales, "methods", AsyncMock(return_value=["wallet"]))
            monkeypatch.setattr(automatic, "offer", AsyncMock(return_value={}))
            monkeypatch.setattr(sales.hexapi, "plans", AsyncMock(return_value={"plans": [dict(
                plan_uuid="monthly", managed_devices_available=True, days=30,
                devices=2, traffic_limit_bytes=0, price_minor=100,
            )]}))
            monkeypatch.setattr(sales.hexapi, "balance", AsyncMock(return_value={"spendable_minor": 1000}))
            preview = await sales.checkout(d, uid, tid, "wallet", "site", preview=True)
            first = await sales.checkout(d, uid, tid, "wallet", "site", quote=preview["quote"])
            second = await sales.checkout(d, uid, tid, "wallet", "site", quote=preview["quote"])
            assert first["ref"] == second["ref"]
            assert first["amount"] == 12500
            assert await balance(d, uid) == 7500
            assert await active(d, uid) is None
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_manual_admin_action_issues_offer_with_audited_notification():
    from types import SimpleNamespace

    from backend.admin import Action, apply_action
    from backend.core import one
    from backend.schema import audit, notes

    engine = create_async_engine("sqlite+aiosqlite://")
    try:
        async with engine.begin() as d:
            await d.run_sync(md.create_all)
            uid = await add(d, users, tg=42, invite="manual", marketing=True)
            result = await apply_action("personal_offer", Action(id=uid, data={"percent": 15}), d, SimpleNamespace(id=uid))
            assert result["percent"] == 15
            assert await one(d, audit, audit.c.action == "personal_offer")
            note = await one(d, notes, notes.c.uid == uid)
            assert "15%" in note.body
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_offer_is_private_and_expires(monkeypatch):
    from backend import offers

    engine = create_async_engine("sqlite+aiosqlite://")
    try:
        async with engine.begin() as d:
            await d.run_sync(md.create_all)
            uid = await add(d, users, tg=42, invite="private")
            other = await add(d, users, tg=43, invite="other")
            offer = await offers.issue(d, uid, 10)
            assert await offers.active(d, other) is None
            monkeypatch.setattr(offers, "now", lambda: offer.expires)
            assert await offers.active(d, uid) is None
    finally:
        await engine.dispose()


@pytest.mark.asyncio
@pytest.mark.parametrize("hours,expected", [(3, 0), (4, 1)])
async def test_trial_offer_waits_four_hours(monkeypatch, hours, expected):
    from unittest.mock import AsyncMock

    from backend import offers
    from backend.schema import subs, tariffs

    engine = create_async_engine("sqlite+aiosqlite://")
    try:
        async with engine.begin() as d:
            await d.run_sync(md.create_all)
            uid = await add(d, users, tg=42, invite="trial-offer", marketing=True)
            tid = await add(d, tariffs, plan="trial", name="Пробник", trial=True)
            stamp = 2_000_000_000
            await d.execute(users.update().values(created=stamp - 86400))
            await add(d, subs, uid=uid, tid=tid, remote="test", status="expired", end=stamp - hours * 3600)
            monkeypatch.setattr(offers, "now", lambda: stamp)
            notify = AsyncMock()
            monkeypatch.setattr(offers, "notify", notify)
            await offers.schedule(d)
            assert notify.await_count == expected
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_personal_discount_applies_in_real_checkout_preview(monkeypatch):
    from unittest.mock import AsyncMock

    from backend import automatic, sales
    from backend.offers import issue
    from backend.schema import tariffs

    engine = create_async_engine("sqlite+aiosqlite://")
    try:
        async with engine.begin() as d:
            await d.run_sync(md.create_all)
            uid = await add(d, users, tg=42, invite="preview")
            tid = await add(d, tariffs, plan="monthly", name="Месяц", days=30,
                            devices=2, enabled=True, prices={"wallet": 13900})
            await issue(d, uid, 15)
            monkeypatch.setattr(sales, "methods", AsyncMock(return_value=["wallet"]))
            monkeypatch.setattr(automatic, "offer", AsyncMock(return_value={}))
            result = await sales.checkout(d, uid, tid, "wallet", "site", preview=True)
            assert result["amount"] == 11800
            assert result["currency"] == "RUB"
            assert result["quote"]
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_inactive_offer_is_once_per_activity_and_requires_marketing(monkeypatch):
    from unittest.mock import AsyncMock

    from backend import offers
    from backend.schema import notes

    engine = create_async_engine("sqlite+aiosqlite://")
    try:
        async with engine.begin() as d:
            await d.run_sync(md.create_all)
            uid = await add(d, users, tg=42, invite="inactive", marketing=True)
            await add(d, users, tg=43, invite="optout")
            await d.execute(users.update().values(created=1))
            monkeypatch.setattr(offers, "now", lambda: 10 * 86400)
            notify = AsyncMock()
            monkeypatch.setattr(offers, "notify", notify)
            await offers.schedule(d)
            notify.assert_awaited_once()
            assert notify.await_args.args[1] == uid
            key = notify.await_args.args[2]
            await add(d, notes, uid=uid, key=key, body="sent")
            await offers.schedule(d)
            assert notify.await_count == 1
    finally:
        await engine.dispose()
