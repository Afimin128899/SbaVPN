"""Exercise the Telegram bot screens with an isolated DB and mocked supplier."""

from unittest.mock import AsyncMock

import pytest
import pytest_asyncio
from fastapi import HTTPException
from sqlalchemy.ext.asyncio import create_async_engine

from backend.core import add, cache, edit, one, seal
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
    monkeypatch.setattr("bot.connection.now", lambda: STAMP)
    monkeypatch.setattr(cache, "set", AsyncMock(return_value=True))
    monkeypatch.setattr(cache, "mget", AsyncMock(return_value=[None]))
    monkeypatch.setattr(cache, "delete", AsyncMock())
    monkeypatch.setattr(cache, "eval", AsyncMock())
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


@pytest.mark.parametrize(
    "state",
    [
        {"status": "expired"},
        {"status": "frozen"},
        {"status": "unknown"},
        {"end": 0},
        {"end": STAMP},
    ],
)
async def test_bot_does_not_offer_inaccessible_actions(fixture, state):
    d, u, subscription, provider = fixture
    sid = await subscription(**state)
    _, _, buttons = await page(d, u, f"sub:{sid}")
    assert not any(
        b.web_app or (b.callback_data or "").startswith(("devices:", "plan:", "packs:"))
        for row in buttons
        for b in row
    )
    provider.assert_not_awaited()


async def test_bot_active_deadline_is_explicit_and_in_moscow_time(fixture):
    d, u, subscription, provider = fixture
    from datetime import UTC, datetime, timedelta

    sid = await subscription(end=STAMP + 60)
    _, body, _ = await page(d, u, f"sub:{sid}")
    stamp = datetime.fromtimestamp(STAMP + 60, UTC) + timedelta(hours=3)
    assert stamp.strftime("%d.%m.%Y %H:%M МСК") in body
    provider.assert_not_awaited()


@pytest.mark.parametrize("code", ["android", "ios", "mac", "windows", "linux", "tv"])
async def test_bot_guide_platform_selection_and_private_link(fixture, code):
    from bot.connection import GUIDES, qr_card
    from bot.icons import decorate

    d, u, subscription, provider = fixture
    _, _, chooser = await page(d, u, "guide")
    links = [b.callback_data for row in chooser for b in row]
    assert set(links) >= {f"guide:0:{key}" for key in GUIDES}
    _, trial, rows = await page(d, u, f"guide:0:{code}")
    assert "активная подписка" in trial
    assert any(b.callback_data == "buy" for row in rows for b in row)
    secret = "https://provider.invalid/sub/owner-only"
    sid = await subscription(link=seal(secret))
    _, text, rows = await page(d, u, f"guide:0:{code}")
    assert GUIDES[code][0] in text and "1. " in text and "3. " in text
    assert secret not in text
    assert any(b.copy_text and b.copy_text.text == secret for row in rows for b in row)
    assert any(b.url == GUIDES[code][1] for row in rows for b in row)
    assert any(b.callback_data == f"subqr:{sid}" for row in rows for b in row) == (
        code != "tv"
    )
    assert all(
        len((b.callback_data or "").encode()) <= 64
        for row in decorate(rows)
        for b in row
    )
    assert (await qr_card(d, u.id, sid))[0] == secret
    with pytest.raises(HTTPException):
        await qr_card(d, u.id + 1, sid)
    other = await subscription(link=seal("https://provider.invalid/other"))
    _, text, rows = await page(d, u, f"guide:0:{code}")
    assert "Выберите подписку" in text
    assert not any(b.copy_text for row in rows for b in row)
    assert any(b.callback_data == f"guide:{other}:{code}" for row in rows for b in row)
    await edit(d, subs, sid, end=STAMP)
    assert await qr_card(d, u.id, sid) is None
    _, text, rows = await page(d, u, f"guide:{sid}:{code}")
    assert "неактивна" in text and not any(b.copy_text for row in rows for b in row)
    with pytest.raises(HTTPException):
        await page(d, u, "guide:999:ios")
    provider.assert_not_awaited()


@pytest.mark.parametrize(
    ("state", "expected"),
    [
        ("active", "Лимит устройств исчерпан"),
        ("expired", "Срок действия истёк"),
        ("frozen", "Подписка приостановлена"),
        ("transition", "переход на новую сеть"),
        ("outage", "Не удалось подтвердить"),
        ("other", "Не удалось подтвердить"),
        ("spoof", "Не удалось подтвердить"),
        ("unsupported", "Не удалось проверить устройства"),
        ("free", "Есть свободные места"),
        ("missing", "остаток неизвестен"),
    ],
)
async def test_diagnose_fresh_provider_check(fixture, monkeypatch, state, expected):
    from datetime import UTC, datetime

    d, u, subscription, provider = fixture
    sid = await subscription(devices=2, link=seal("https://provider.invalid/owner"))
    sub = await one(d, subs, subs.c.id == sid)
    data = dict(
        subscription_id=sub.remote,
        telegram_id=u.tg,
        plan_uuid="term",
        status=state if state in ("expired", "frozen") else "active",
        devices=2,
        traffic_limit_bytes=2**30,
        traffic_used_bytes=2**30,
        end_date=datetime.fromtimestamp(STAMP + 3600, UTC).isoformat(),
    )
    if state == "transition":
        data["device_enrollment"] = "transition_pending"
    elif state == "other":
        data["telegram_id"] = 123
    elif state == "spoof":
        data["subscription_id"] = "another-sub"
    elif state == "missing":
        data.pop("traffic_used_bytes")
    info = AsyncMock(return_value=data)
    if state == "outage":
        info.side_effect = ProviderError("upstream_unavailable")
    monkeypatch.setattr(hexapi, "info", info)
    provider.side_effect = (
        ProviderError("unsupported_for_product") if state == "unsupported" else None
    )
    provider.return_value = (
        [{"id": 1, "hwid": "private-hwid", "ip": "private-ip"}, {"id": 2}]
        if state != "free"
        else [{"id": 1}]
    )
    _, caption, buttons = await page(d, u, f"diagnose:{sid}")
    assert expected in caption
    assert all(
        part not in caption
        for part in ["private-hwid", "private-ip", "provider.invalid", "403"]
    )
    if state in ("expired", "frozen", "other", "outage", "spoof", "transition"):
        provider.assert_not_awaited()
    else:
        provider.assert_awaited_once()
    if state == "active":
        assert "0 ГБ" in caption and any(
            b.callback_data == f"devices:{sid}" for row in buttons for b in row
        )
    if state in ("other", "spoof", "outage"):
        assert not (await one(d, subs, subs.c.id == sid)).traffic_cap
    cache.set.return_value = False
    assert "15 секунд" in (await page(d, u, f"diagnose:{sid}"))[1]
    info.assert_awaited_once()
    with pytest.raises(HTTPException):
        await page(d, u, "diagnose:999")


async def test_bot_subscription_flags_are_independent(fixture):
    d, u, _, _ = fixture
    _, _, rows = await page(d, u, "settings")
    assert (
        sum(
            1
            for row in rows
            for b in row
            if (b.callback_data or "").startswith("toggle:")
        )
        == 4
    )
    await page(d, u, "toggle:traffic_alerts")
    user = await one(d, users, users.c.id == u.id)
    assert (
        user.alerts
        and user.access_alerts
        and not user.traffic_alerts
        and not user.marketing
    )
    with pytest.raises(HTTPException):
        await page(d, user, "toggle:blocked")
