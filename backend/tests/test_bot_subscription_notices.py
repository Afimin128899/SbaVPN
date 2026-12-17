"""Exercise the Telegram bot screens with an isolated DB and mocked supplier."""

from unittest.mock import AsyncMock

import pytest
import pytest_asyncio
from fastapi import HTTPException
from sqlalchemy.ext.asyncio import create_async_engine

from backend.core import add, one
from backend.integrations.hexpartners import ProviderError, hexapi
from backend.schema import md, subs, tariffs, users
from bot.main import page

STAMP = 1_800_000_000
FULL = "Все места по текущему лимиту заняты. Для нового устройства освободите место."
pytestmark = pytest.mark.asyncio


@pytest_asyncio.fixture
async def fixture(monkeypatch):
    engine = create_async_engine("sqlite+aiosqlite://")
    monkeypatch.setenv("MINI_APP_URL", "https://app.test/mini/")
    monkeypatch.setattr("bot.main.now", lambda: STAMP)
    # No real supplier or Telegram is reachable through these bot paths.
    provider = AsyncMock(side_effect=AssertionError("unexpected provider request"))
    monkeypatch.setattr(hexapi, "devices", provider)
    try:
        async with engine.begin() as d:
            await d.run_sync(md.create_all)
            uid = await add(d, users, tg=42, name="Test", invite="test")
            u = await one(d, users, users.c.id == uid)
            term = await add(d, tariffs, name="На месяц", days=30, plan="term")
            lifetime = await add(d, tariffs, name="Навсегда", days=0, plan="lifetime")

            async def subscription(*, status="active", end=STAMP + 3600, days=30, **kw):
                remote = f"sub-{status}-{end}-{days}-{kw}"
                return await add(
                    d,
                    subs,
                    uid=uid,
                    tid=term if days else lifetime,
                    remote=remote,
                    status=status,
                    end=end,
                    **kw,
                )

            yield d, u, subscription, provider
    finally:
        await engine.dispose()


@pytest.mark.parametrize(
    ("status", "end", "days", "list_text", "card_text"),
    [
        ("active", STAMP, 30, "Истекла", "Истекла"),
        ("expired", STAMP + 3600, 30, "Истекла", "Истекла"),
        ("frozen", STAMP - 1, 30, "Приостановлена", "Приостановлена"),
        ("unknown", STAMP - 1, 30, "Проверить", "Уточните статус в поддержке"),
        ("active", STAMP - 1, 0, "Активна", "Активна"),
        ("active", 0, 30, "Срок уточняется", "Дата окончания пока неизвестна"),
    ],
)
async def test_bot_list_and_card_do_not_confuse_expiry(
    fixture, status, end, days, list_text, card_text
):
    d, u, subscription, provider = fixture
    sid = await subscription(status=status, end=end, days=days)
    _, _, buttons = await page(d, u, "subscriptions")
    entry = next(b for row in buttons for b in row if b.callback_data == f"sub:{sid}")
    _, text, _ = await page(d, u, f"sub:{sid}")
    assert list_text in entry.text
    assert card_text in text
    if list_text != "Истекла":
        assert "Истекла" not in entry.text and "Истекла" not in text
    provider.assert_not_awaited()


async def test_bot_capacity_uses_live_list_and_positive_quota(fixture):
    d, u, subscription, provider = fixture
    sid = await subscription(devices=2)
    result = [{"id": 1, "name": "Телефон"}, {"id": 2, "name": "Ноутбук"}]
    provider.side_effect = [
        result,
        result[:1],
        [*result, {"id": 3, "name": "Планшет"}],
        [],
        ProviderError("upstream_unavailable"),
        result,
    ]
    _, full, buttons = await page(d, u, f"devices:{sid}")
    assert "Занято мест · 2 из 2" in full and FULL in full
    assert any(b.callback_data == f"unlink:{sid}:1" for row in buttons for b in row)
    _, spare, _ = await page(d, u, f"devices:{sid}")
    assert "Занято мест · 1 из 2" in spare and FULL not in spare
    _, mismatch, _ = await page(d, u, f"devices:{sid}")
    assert "Занято мест · 3 из 2" in mismatch and FULL not in mismatch
    _, empty, _ = await page(d, u, f"devices:{sid}")
    assert "Занято мест · 0 из 2" in empty and FULL not in empty
    with pytest.raises(ProviderError) as failure:
        await page(d, u, f"devices:{sid}")
    assert failure.value.code == "upstream_unavailable"
    unknown = await subscription(devices=0)
    _, text, _ = await page(d, u, f"devices:{unknown}")
    assert "Занято мест" not in text and FULL not in text


@pytest.mark.parametrize(
    ("fields", "message"),
    [
        ({"status": "active", "end": STAMP}, "Срок подписки истёк"),
        ({"status": "expired"}, "Срок подписки истёк"),
        ({"status": "active", "end": 0}, "Подписка недоступна"),
        ({"status": "frozen", "end": STAMP - 1}, "Подписка недоступна"),
        ({"status": "active", "transition": True}, "Подписка недоступна"),
    ],
)
async def test_bot_does_not_check_quota_for_unavailable_subscription(
    fixture, fields, message
):
    d, u, subscription, provider = fixture
    sid = await subscription(devices=1, **fields)
    with pytest.raises(HTTPException) as unavailable:
        await page(d, u, f"devices:{sid}")
    assert message in unavailable.value.detail
    assert FULL not in unavailable.value.detail
    provider.assert_not_awaited()
