"""Offline checks for the owner-only bot administration screens."""

from unittest.mock import AsyncMock

import pytest
from sqlalchemy.ext.asyncio import create_async_engine

from backend.core import add, one, seal
from backend.schema import admins, audit, md, roles, topups, users
from bot import admin_panel


class FakeCache:
    def __init__(self):
        self.data = {}

    async def get(self, key):
        return self.data.get(key)

    async def set(self, key, value, ex=0):
        self.data[key] = value

    async def delete(self, key):
        self.data.pop(key, None)


class FakeMessage:
    def __init__(self, text=""):
        self.text = text
        self.sent = []

    async def answer(self, text, **kwargs):
        self.sent.append((text, kwargs))


@pytest.mark.asyncio
async def test_bot_admin_is_owner_only_and_has_summary(monkeypatch):
    engine = create_async_engine("sqlite+aiosqlite://")
    cache = FakeCache()
    monkeypatch.setattr(admin_panel, "cache", cache)
    monkeypatch.setattr(admin_panel, "env", lambda key, default="": "100" if key == "ADMIN_IDS" else default)
    try:
        async with engine.begin() as d:
            await d.run_sync(md.create_all)
            role_id = await add(d, roles, role="owner")
            owner_id = await add(d, users, tg=100, name="Owner", invite="owner")
            await add(d, admins, uid=owner_id, role_id=role_id, password="x", otp="x")
            plain_id = await add(d, users, tg=200, name="Plain", invite="plain")
            owner = await one(d, users, users.c.id == owner_id)
            plain = await one(d, users, users.c.id == plain_id)
            message = FakeMessage()
            await admin_panel.render(message, plain, "adm:home", d)
            assert "только владельцу" in message.sent[-1][0]
            await admin_panel.render(message, owner, "adm:home", d)
            text = message.sent[-1][0]
            assert "SbaVPN · Админка" in text
            assert "Пользователи: 2" in text
            assert "Заявки СБП" in str(message.sent[-1][1])
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_bot_admin_search_and_manual_offer_require_otp(monkeypatch):
    from backend import admin as admin_module
    from backend.core import add as add_row
    from backend.schema import settings

    engine = create_async_engine("sqlite+aiosqlite://")
    cache = FakeCache()
    monkeypatch.setattr(admin_panel, "cache", cache)
    monkeypatch.setattr(admin_panel, "env", lambda key, default="": "100" if key == "ADMIN_IDS" else default)
    step_up = AsyncMock()
    monkeypatch.setattr(admin_panel, "admin_step_up", step_up)
    notify = AsyncMock()
    monkeypatch.setattr(admin_module, "notify", notify)
    try:
        async with engine.begin() as d:
            await d.run_sync(md.create_all)
            role_id = await add_row(d, roles, role="owner")
            owner_id = await add_row(d, users, tg=100, name="Owner", invite="owner")
            await add_row(d, admins, uid=owner_id, role_id=role_id, password="x", otp="x")
            target_id = await add_row(d, users, tg=200, name="Анна Клиент", username="anna", invite="target", marketing=True)
            await add_row(d, settings, key="offer_settings", value={"enabled": True})
            owner = await one(d, users, users.c.id == owner_id)
            message = FakeMessage()
            await admin_panel.render(message, owner, "adm:search", d)
            state = cache.data[admin_panel.STATE + str(owner_id)]
            search_message = FakeMessage("Анна")
            await admin_panel.handle_input(search_message, d, owner, __import__("json").loads(state))
            assert "Анна Клиент" in search_message.sent[-1][0]
            await admin_panel.render(message, owner, f"adm:offer:{target_id}:15", d)
            assert "код из приложения 2FA" in message.sent[-1][0]
            assert step_up.await_count == 0
            state = __import__("json").loads(cache.data[admin_panel.STATE + str(owner_id)])
            await admin_panel.handle_input(FakeMessage("123456"), d, owner, state)
            step_up.assert_awaited_once_with(owner_id, "123456", "personal_offer")
            notify.assert_awaited_once()
            assert "15%" in notify.await_args.args[3]
            assert await one(d, audit, audit.c.uid == owner_id, audit.c.action == "personal_offer")
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_bot_admin_topup_card_uses_unified_method_name(monkeypatch):
    engine = create_async_engine("sqlite+aiosqlite://")
    try:
        async with engine.begin() as d:
            await d.run_sync(md.create_all)
            uid = await add(d, users, tg=1, name="Клиент", invite="u")
            tid = await add(
                d,
                topups,
                uid=uid,
                amount=10000,
                method="sbp_link",
                status="pending",
                ref="r",
                invoice=seal("https://pay.invalid/test"),
            )
            text, buttons = await admin_panel.topup_card(d, tid)
            assert "СБП, вручную" in text
            labels = [b.text for row in buttons for b in row]
            assert "Подтвердить" in labels and "Отклонить" in labels
    finally:
        await engine.dispose()
