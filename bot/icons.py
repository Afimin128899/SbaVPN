"""Publish the bundled artwork on an administrator's first start or explicit command."""

from pathlib import Path

from aiogram.exceptions import TelegramBadRequest
from aiogram.types import FSInputFile, InputSticker

files = sorted(Path(__file__).with_name("emoji").glob("*.png"))
symbols = dict(
    zip(
        [p.stem[3:] for p in files],
        "🌀⚡📚📶♾🏠🔄👤⚙🖥💳👛🎁👑🎧✅❌🕒🔑📱🔔🎟",
        strict=True,
    )
)
ids = {}


async def load_icons(bot, owner=None):
    username = (await bot.me()).username
    name = "SbaSilver_by_" + username
    try:
        pack = await bot.get_sticker_set(name)
    except TelegramBadRequest as exc:
        if not owner or not any(
            msg in exc.message.lower()
            for msg in (
                "stickerset_invalid",
                "sticker set not found",
                "sticker set name is invalid",
                "sticker set invalid",
            )
        ):
            raise
        await bot.create_new_sticker_set(
            user_id=owner,
            name=name,
            title="SbaVPN · Silver",
            sticker_type="custom_emoji",
            stickers=[
                InputSticker(
                    sticker=FSInputFile(p),
                    format="static",
                    emoji_list=[symbols[p.stem[3:]]],
                )
                for p in files
            ],
        )
        pack = await bot.get_sticker_set(name)
    # Match the associated emoji, even if the owner reordered the pack.
    by_symbol = {
        s.emoji.replace("\ufe0f", ""): s.custom_emoji_id
        for s in pack.stickers
        if s.emoji and s.custom_emoji_id
    }
    ids.clear()
    ids.update({k: by_symbol[v] for k, v in symbols.items() if v in by_symbol})
    return "https://t.me/addemoji/" + name


actions = dict(
    report="clock",
    buy="crown",
    trial="gift",
    gift="gift",
    present="gift",
    sendgift="card",
    claim="gift",
    terms="clock",
    category="layers",
    term="layers",
    subscriptions="key",
    balance="wallet",
    promo="promo",
    referral="gift",
    profile="profile",
    support="support",
    connect="signal",
    news="bell",
    settings="settings",
    menu="home",
    plan="layers",
    pay="card",
    sync="arrows",
    restore="arrows",
    login="key",
    order="clock",
    sub="key",
    toggle="settings",
    help="devices",
    paysupport="card",
    clear="cross",
)
apps = dict(
    home="logo", plans="layers", connect="devices", support="support", history="card"
)


def decorate(rows, custom=True):
    def icon(b):
        action = (b.callback_data or "").split(":")[0]
        key = actions.get(action)
        if b.web_app:
            key = apps.get(b.web_app.url.split("?page=")[-1].split("&", 1)[0])
        if b.copy_text:
            key = "layers"
        if b.url:
            key = (
                "card"
                if b.text.startswith("Оплатить")
                else "signal"
                if b.text == "Подключиться"
                else "bell"
            )
        if b.url and "?section=" in b.url:
            section = b.url.split("?section=")[-1]
            key = {
                "support_tickets": "support",
                "sbp_requests": "wallet",
                "users": "profile",
                "subscriptions": "key",
                "tariffs": "layers",
                "promo_codes": "promo",
                "orders": "check",
                "payments": "card",
                "payment_providers": "settings",
                "wallet_entries": "wallet",
                "referrals": "gift",
                "broadcasts": "bell",
                "channel": "signal",
                "settings": "settings",
                "assets": "layers",
                "admins": "crown",
                "audit_logs": "clock",
                "background_jobs": "arrows",
                "backup": "server",
            }.get(section, "settings")
        if action == "category":
            name = b.text.partition(" · ")[0].casefold()
            key = {"премиум": "crown", "про": "bolt"}.get(name, "layers")
        if b.callback_data == "term:0":
            key = "infinity"
        if b.text.startswith("Подключить VPN"):
            key = "signal"
        if b.text == "Продлить":
            key = "arrows"
        if b.text in ("Активировать", "Проверить и активировать"):
            key = "check"
        if b.text.startswith("Назад"):
            key = "arrows"
        key = key or "bolt"
        if custom and ids.get(key):
            return b.model_copy(update={"icon_custom_emoji_id": ids[key]})
        return b.model_copy(update={"text": symbols[key] + " " + b.text})

    return [[icon(b) for b in row] for row in rows]


def glyph(key):
    symbol = symbols[key]
    if ids.get(key):
        return f'<tg-emoji emoji-id="{ids[key]}">{symbol}</tg-emoji>'
    return symbol


async def with_icons(rows, send):
    """Retry only rejected requests, never ambiguous network failures."""
    try:
        return await send(decorate(rows), True)
    except TelegramBadRequest:
        if not ids:
            raise
        return await send(decorate(rows, False), False)
