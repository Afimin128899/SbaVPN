"""Seven-step onboarding reminders for users who never activated a trial."""

from unittest.mock import AsyncMock

import pytest
from sqlalchemy.ext.asyncio import create_async_engine

from backend.core import add
from backend.schema import md, subs, tariffs, users
from backend.workers import main


@pytest.mark.asyncio
@pytest.mark.parametrize("hours", main.TRIAL_ONBOARDING_HOURS)
async def test_onboarding_enqueues_once_at_each_threshold(monkeypatch, hours):
    engine = create_async_engine("sqlite+aiosqlite://")
    notify = AsyncMock()
    monkeypatch.setattr(main, "notify", notify)
    try:
        async with engine.begin() as d:
            await d.run_sync(md.create_all)
            stamp = 2_000_000_000
            created = stamp - hours * 3600 - 10
            uid = await add(
                d,
                users,
                tg=100 + hours,
                name="Клиент",
                invite="onboarding-" + str(hours),
                marketing=True,
            )
            await d.execute(users.update().where(users.c.id == uid).values(created=created))
            await main.remind_trial_onboarding(d, uid, created, stamp)
            notify.assert_awaited_once()
            args = notify.await_args.args
            assert args[1] == uid
            assert args[2] == f"trial-onboarding:{uid}:{created}:{hours}"
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_onboarding_skips_users_who_already_activated_access(monkeypatch):
    engine = create_async_engine("sqlite+aiosqlite://")
    notify = AsyncMock()
    monkeypatch.setattr(main, "notify", notify)
    try:
        async with engine.begin() as d:
            await d.run_sync(md.create_all)
            stamp = 2_000_000_000
            created = stamp - 2 * 3600 - 10
            uid = await add(
                d,
                users,
                tg=500,
                name="Клиент",
                invite="activated",
                marketing=True,
            )
            await d.execute(users.update().where(users.c.id == uid).values(created=created))
            tid = await add(d, tariffs, plan="trial", name="Пробник", trial=True)
            await add(
                d,
                subs,
                uid=uid,
                tid=tid,
                remote="remote-test",
                status="active",
                end=stamp + 86400,
            )
            await main.remind_trial_onboarding(d, uid, created, stamp)
            notify.assert_not_awaited()
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_onboarding_skips_blocked_or_unsubscribed_users(monkeypatch):
    engine = create_async_engine("sqlite+aiosqlite://")
    notify = AsyncMock()
    monkeypatch.setattr(main, "notify", notify)
    try:
        async with engine.begin() as d:
            await d.run_sync(md.create_all)
            stamp = 2_000_000_000
            created = stamp - 2 * 3600 - 10
            uid = await add(
                d,
                users,
                tg=600,
                name="Клиент",
                invite="blocked",
                marketing=True,
                blocked=True,
            )
            await d.execute(users.update().where(users.c.id == uid).values(created=created))
            await main.remind_trial_onboarding(d, uid, created, stamp)
            notify.assert_not_awaited()
            uid2 = await add(
                d,
                users,
                tg=601,
                name="Клиент",
                invite="optout",
                marketing=False,
            )
            await d.execute(users.update().where(users.c.id == uid2).values(created=created))
            await main.remind_trial_onboarding(d, uid2, created, stamp)
            notify.assert_not_awaited()
    finally:
        await engine.dispose()


def test_onboarding_message_has_html_and_title():
    text = main.trial_onboarding_text(2)
    assert "<b>Пробный период ждёт</b>" in text
    assert "бесплатный пробный доступ" in text
