"""Offline integration checks for normal admin and free-trial workflows."""

import base64
import io
from datetime import UTC, datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pyotp
import pytest
from aiogram.types import Chat, Message, PhotoSize
from fastapi import Response
from PIL import Image
from sqlalchemy import select

from backend.auth import session
from backend.core import add, count, db, now, one, seal
from backend.schema import admins, audit, notes, orders, roles, subs, tariffs, users
from backend.tests.test_service import client, next_otp
from backend.tests.test_service import isolated as isolated
from bot.main import page, render

pytestmark = [pytest.mark.asyncio, pytest.mark.usefixtures("isolated")]


async def test_financial_step_up_is_single_use_and_audited(monkeypatch):
    secret = pyotp.random_base32()
    next_code = next_otp(monkeypatch, secret)
    cookies = []
    async with db.begin() as d:
        for i, role in ((1, "owner"), (2, "support")):
            uid = await add(d, users, tg=i, invite=str(i))
            await add(
                d,
                admins,
                uid=uid,
                role_id=await add(d, roles, role=role),
                password="unused",
                otp=seal(secret),
            )
            response = Response()
            await session(d, response, uid, "admin")
            cookies.append(response.headers["set-cookie"].split(";")[0])
        await add(d, users, tg=3, invite="3")
    endpoint = "/api/admin/action/credit"
    params = {"id": 3, "data": {"amount": 25}}
    async with client("admin") as c:
        c.headers["cookie"] = cookies[1]
        assert (await c.get("/api/admin/support_tickets")).status_code == 200
        assert (await c.get("/api/admin/users")).status_code == 403
        assert (await c.post(endpoint, json=params)).status_code == 403
        c.headers["cookie"] = cookies[0]
        challenge = await c.post(endpoint, json=params)
        assert (
            challenge.status_code == 403
            and challenge.headers["x-sba-step-up"] == "required"
        )
        otp = next_code()
        done = await c.post(endpoint, json=params, headers=otp)
        assert done.status_code == 200, done.text
        assert (await c.post(endpoint, json=params, headers=otp)).status_code == 409
        assert (
            await c.post(
                "/api/admin/action/admin",
                json={
                    "id": 2,
                    "data": {"enabled": False, "role_id": 2},
                },
                headers=next_code(),
            )
        ).status_code == 200
        c.headers["cookie"] = cookies[1]
        assert (await c.get("/api/admin/support_tickets")).status_code == 401
    async with db.begin() as d:
        assert (await one(d, users, users.c.id == 3)).bonus == 25
        assert await count(d, audit, audit.c.action == "credit") == 1
        assert await count(d, audit, audit.c.action == "2fa_passed") == 2
        assert (
            await count(
                d, notes, notes.c.uid == 1, notes.c.key.like("ops:%:security:%")
            )
            == 2
        )
        assert not await count(d, notes, notes.c.uid == 2)


async def test_trial_visibility_and_checkout_share_eligibility():
    async with db.begin() as d:
        test_ids = {}
        for role in ["fresh", "funded", "settled", "expired"]:
            test_ids[role] = await add(d, users, tg=len(test_ids) + 1, invite=role)
        paid_id = await add(d, tariffs, plan="paid", name="Paid", days=30, devices=1)
        trial_id = await add(
            d,
            tariffs,
            plan="trial",
            name="Пробный",
            days=3,
            devices=1,
            trial=True,
            enabled=True,
        )
        await add(
            d,
            orders,
            uid=test_ids["funded"],
            ref=uuid4().hex,
            currency="RUB",
            method="wallet",
            status="credited",
        )
        await add(
            d,
            orders,
            uid=test_ids["settled"],
            ref=uuid4().hex,
            tid=paid_id,
            currency="RUB",
            method="wallet",
            status="paid",
        )
        await add(
            d,
            subs,
            uid=test_ids["expired"],
            tid=paid_id,
            remote="expired",
            status="expired",
            end=now() - 10,
        )
        trial_pattern = {
            k: any(
                b.callback_data == "trial"
                for row in (
                    await page(d, await one(d, users, users.c.id == uid), "start")
                )[2]
                for b in row
            )
            for k, uid in test_ids.items()
        }
        assert trial_pattern == dict(
            fresh=True, funded=True, settled=False, expired=False
        )
        cookies = {}
        for role, uid in test_ids.items():
            response = Response()
            await session(d, response, uid, "mini")
            cookies[role] = response.headers["set-cookie"].split(";")[0]
    async with client("mini") as c:
        for role in ["fresh", "funded", "settled", "expired"]:
            c.headers["cookie"] = cookies[role]
            result = await c.post(
                "/api/order?preview=true", json={"tid": trial_id, "method": "free"}
            )
            assert result.status_code == (
                200 if role in ("fresh", "funded") else 400
            ), result.text
    async with db.begin() as d:
        assert (
            await d.scalar(select(orders.c.id).where(orders.c.tid == trial_id)) is None
        )


async def test_bot_editor_preview_publish_disable_restore_and_file_cache(monkeypatch):
    from backend.core import cache

    secret = pyotp.random_base32()
    code = next_otp(monkeypatch, secret)
    async with db.begin() as d:
        uid = await add(d, users, tg=1, name="Owner", invite="owner")
        rid = await add(d, roles, role="owner")
        await add(d, admins, uid=uid, role_id=rid, password="unused", otp=seal(secret))
        response = Response()
        await session(d, response, uid, "admin")
    image = io.BytesIO()
    Image.new("RGB", (480, 200), "#334455").save(image, "PNG")
    upload = "data:image/png;base64," + base64.b64encode(image.getvalue()).decode()
    response = response.headers["set-cookie"].split(";")[0]
    endpoint = "/api/admin/bot-editor/home"
    async with client("admin") as c:
        c.headers["cookie"] = response
        listing = await c.get("/api/admin/bot-editor")
        assert listing.status_code == 200 and any(
            v["section"] == "home" for v in listing.json()
        )
        initial = (await c.get(endpoint)).json()
        screen = {
            "heading": "Наш VPN",
            "intro": "Семейный <доступ>",
            "emoji": "123456",
            "upload": upload,
            "buttons": {
                "cb:balance": {"label": "Кошелёк", "order": -2, "emoji": "123"},
                "cb:promo": {"hide": True},
            },
        }
        change = {"version": initial["version"], "screen": screen}
        preview = await c.post(endpoint + "?preview=true", json=change)
        assert preview.status_code == 200, preview.text
        assert preview.json()["screen"]["photo"].startswith("/9j/")
        assert (await c.get(endpoint)).json() == initial
        missing_otp = await c.post(endpoint, json=change)
        assert missing_otp.status_code == 403
        assert missing_otp.headers["x-sba-step-up"] == "required"
        published = await c.post(endpoint, json=change, headers=code())
        assert published.status_code == 200, published.text
        current = published.json()
        assert current["version"] != initial["version"]
        current["screen"].pop("photo")
        current["screen"]["keep_photo"] = True

        # The real renderer handles a normal private /start using only a mock Telegram bot.
        received = Message(
            message_id=100,
            date=datetime.now(UTC),
            chat=Chat(id=1, type="private"),
            photo=[
                PhotoSize(
                    file_id="file-id-from-mock",
                    file_unique_id="photo",
                    width=480,
                    height=200,
                )
            ],
        )
        m = SimpleNamespace(
            bot=SimpleNamespace(id=249891),
            chat=received.chat,
            message_id=100,
            answer_photo=AsyncMock(return_value=received),
        )
        who = SimpleNamespace(id=1, first_name="Owner", username="local")
        await render(m, who, "start", False)
        _, kwargs = m.answer_photo.call_args
        assert "Семейный &lt;доступ&gt;" in kwargs["caption"]
        assert (
            "<b>Наш VPN</b>" in kwargs["caption"]
            and "<b>Баланс</b>" in kwargs["caption"]
        )
        assert 'emoji-id="123456"' in kwargs["caption"]
        edited_buttons = [
            b for row in kwargs["reply_markup"].inline_keyboard for b in row
        ]
        assert (
            edited_buttons[0].callback_data == "balance"
            and edited_buttons[0].text == "Кошелёк"
        )
        assert not any(b.callback_data == "promo" for b in edited_buttons)
        assert edited_buttons[0].icon_custom_emoji_id == "123"
        assert any(b.callback_data == "buy" for b in edited_buttons)
        assert hasattr(m.answer_photo.call_args.args[0], "read")
        await render(m, who, "start", False)
        assert m.answer_photo.call_args.args[0] == "file-id-from-mock"

        current["screen"]["enabled"] = False
        disabled = await c.post(endpoint, json=current, headers=code())
        assert disabled.status_code == 200, disabled.text
        await render(m, who, "start", False)
        assert "Добро пожаловать" in m.answer_photo.call_args.kwargs["caption"]
        restored = await c.post(
            endpoint,
            json={"reset": True, "version": disabled.json()["version"]},
            headers=code(),
        )
        assert restored.status_code == 200 and restored.json()["screen"] == {}
        assert (await c.get(endpoint)).json() == initial
        assert await cache.get("screen:1") is None


async def test_telegram_ruble_mode_needs_owner_and_prices_preserves_catalog(
    monkeypatch,
):
    from backend.core import setting
    from backend.sales import methods
    from backend.schema import providers, settings

    secret = pyotp.random_base32()
    next_code = next_otp(monkeypatch, secret)
    cookies = []
    prices = {"wallet": 13900, "stars": 107}
    async with db.begin() as d:
        for i, role in enumerate(["owner", "support"], 1):
            uid = await add(d, users, tg=i, invite=str(i))
            await add(
                d,
                admins,
                uid=uid,
                role_id=await add(d, roles, role=role),
                password="unused",
                otp=seal(secret),
            )
            response = Response()
            await session(d, response, uid, "admin")
            cookies.append(response.headers["set-cookie"].split(";")[0])
        await add(
            d, settings, key="rub_catalog", value={"enabled": False, "marker": 123}
        )

    endpoint = "/api/admin/action/telegram_rub"
    enable = {"data": {"previous": False, "enabled": True}}
    async with client("admin") as c:
        c.headers["cookie"] = cookies[1]
        assert (
            await c.post(endpoint, json=enable, headers=next_code())
        ).status_code == 403
        c.headers["cookie"] = cookies[0]
        challenge = await c.post(endpoint, json=enable)
        assert (
            challenge.status_code == 403
            and challenge.headers["x-sba-step-up"] == "required"
        )
        assert (
            await c.post(endpoint, json=enable, headers=next_code())
        ).status_code == 409
        async with db.begin() as d:
            await add(d, providers, name="wallet", enabled=True)
            await add(d, providers, name="stars", enabled=True)
            await add(
                d,
                tariffs,
                plan="paid",
                name="Стандарт",
                enabled=True,
                devices=2,
                days=30,
                prices=prices,
            )
        before = (await c.get("/api/admin/dashboard")).json()["telegram_payments"]
        assert not before["enabled"] and before["wallet"] and before["plans"] == 1
        assert before["star_rate"] == 130 and before["minimum"] == 10
        assert (await c.post(endpoint, json=enable, headers=next_code())).json() == {
            "enabled": True
        }
        assert (
            await c.post(endpoint, json=enable, headers=next_code())
        ).status_code == 409
        after = (await c.get("/api/admin/dashboard")).json()["telegram_payments"]
        assert after["enabled"] and after["rub_catalog"] and "stars" in after["methods"]
        async with db.begin() as d:
            assert await methods(d, "rub_chat") == ["wallet"]
        disable = {"data": {"previous": True, "enabled": False}}
        assert (await c.post(endpoint, json=disable, headers=next_code())).json() == {
            "enabled": False
        }
    async with db.begin() as d:
        assert await methods(d, "rub_chat") == []
        assert await setting(d, "rub_catalog") == {
            "enabled": True,
            "bot": False,
            "marker": 123,
        }
        assert (await one(d, tariffs)).prices == prices
        assert await count(d, audit, audit.c.action == "telegram_rub") == 2
