from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from backend.workers import main


@pytest.mark.asyncio
@pytest.mark.parametrize("hours", [48, 24, 10, 5])
async def test_trial_reminder_enqueues_once_per_term(monkeypatch, hours):
    notify = AsyncMock()
    monkeypatch.setattr(main, "notify", notify)
    end = 2_000_000_000
    await main.remind_trial(None, 12, 34, end, end - 72 * 3600, end - hours * 3600)
    assert notify.await_count == 1
    args = notify.await_args.args
    assert args[1] == 34
    assert args[2] == f"trial-reminder:12:{end}:{hours}"
    assert str(hours) in args[3]


@pytest.mark.asyncio
@pytest.mark.parametrize("remaining", [11 * 3600, 9 * 3600, -1])
async def test_trial_reminder_does_not_send_missed_or_expired_threshold(monkeypatch, remaining):
    notify = AsyncMock()
    monkeypatch.setattr(main, "notify", notify)
    end = 2_000_000_000
    await main.remind_trial(None, 12, 34, end, end - 72 * 3600, end - remaining)
    notify.assert_not_awaited()


@pytest.mark.asyncio
async def test_short_trial_does_not_send_threshold_at_creation(monkeypatch):
    notify = AsyncMock()
    monkeypatch.setattr(main, "notify", notify)
    end = 2_000_000_000
    await main.remind_trial(None, 12, 34, end, end - 5 * 3600, end - 5 * 3600)
    notify.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize("condition", ["optout", "late", "purchased"])
async def test_trial_reminder_not_delivered_when_no_longer_eligible(monkeypatch, condition):
    end = 2_000_000_000
    note = SimpleNamespace(uid=34, id=1, key=f"trial-reminder:12:{end}:10", body="text", sent=False)
    user = SimpleNamespace(
        id=34, alerts=True, traffic_alerts=True, access_alerts=True,
        marketing=condition != "optout", blocked=False,
    )
    subscription = SimpleNamespace(id=12, tid=1, created=end - 72 * 3600, end=end, status="active")
    tariff = SimpleNamespace(trial=True)
    values = {main.notes: note, main.users: user, main.subs: subscription, main.tariffs: tariff}

    async def lookup(_d, table, *_conditions):
        return values[table]

    monkeypatch.setattr(main, "one", lookup)
    monkeypatch.setattr(main, "now", lambda: end - 10 * 3600 + (120 if condition == "late" else 0))
    db = SimpleNamespace(scalar=AsyncMock(return_value=1 if condition == "purchased" else None))
    bot = SimpleNamespace(send_message=AsyncMock())
    await main.deliver(db, bot, SimpleNamespace(kind="notify", target=1))
    bot.send_message.assert_not_awaited()


@pytest.mark.asyncio
async def test_trial_reminder_delivers_button_for_eligible_user(monkeypatch):
    end = 2_000_000_000
    note = SimpleNamespace(uid=34, id=1, key=f"trial-reminder:12:{end}:10", body="text", sent=False)
    user = SimpleNamespace(id=34, tg=42, alerts=True, traffic_alerts=True, access_alerts=True, marketing=True, blocked=False)
    sub = SimpleNamespace(id=12, tid=1, created=end - 72 * 3600, end=end, status="active")
    values = {main.notes: note, main.users: user, main.subs: sub, main.tariffs: SimpleNamespace(trial=True)}

    async def lookup(_d, table, *_conditions):
        return values[table]

    async def with_icons(rows, send):
        await send(rows, False)

    monkeypatch.setattr(main, "one", lookup)
    monkeypatch.setattr(main, "now", lambda: end - 10 * 3600)
    monkeypatch.setattr(main, "edit", AsyncMock())
    monkeypatch.setattr(main.cache, "get", AsyncMock(return_value=None))
    monkeypatch.setattr(main.cache, "set", AsyncMock(return_value=True))
    monkeypatch.setattr(main.icons, "with_icons", with_icons)
    bot = SimpleNamespace(id=1, send_message=AsyncMock())
    await main.deliver(SimpleNamespace(scalar=AsyncMock(return_value=None)), bot, SimpleNamespace(kind="notify", target=1))
    bot.send_message.assert_awaited_once()
    markup = bot.send_message.await_args.kwargs["reply_markup"]
    assert markup.inline_keyboard[0][0].callback_data == "buy"
    main.edit.assert_awaited_once()
