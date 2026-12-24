"""Apply the runtime editor after the real callbacks and captions are built."""

import base64
import hashlib
import re
from html import escape, unescape
from urllib.parse import parse_qs, urlsplit

from aiogram.types import BufferedInputFile

from backend.assets import valid
from backend.core import setting


def control_key(b):
    if b.callback_data:
        action, _, rest = b.callback_data.partition(":")
        if action == "toggle" and rest in (
            "alerts",
            "traffic_alerts",
            "access_alerts",
            "marketing",
        ):
            return f"cb:{action}:{rest}"
        return f"cb:{action}"
    if b.web_app:
        page = parse_qs(urlsplit(b.web_app.url).query).get("page", ["home"])[0]
        return f"web:{page}"
    return "copy" if b.copy_text else "url"


def visible_length(caption):
    return len(unescape(re.sub(r"<[^>]*>", "", caption)).encode("utf-16-le")) // 2


def presentation(text, buttons, style):
    if not style.get("enabled", True):
        return text, buttons
    base = text
    if heading := style.get("heading"):
        text = re.sub(
            r"<b>[^\n]*?</b>", lambda _: f"<b>{escape(heading)}</b>", text, count=1
        )
    if body := style.get("body"):
        header, _, _ = text.partition("\n\n")
        text = header + "\n\n" + escape(body)
    if emoji := style.get("emoji"):
        tag = f'<tg-emoji emoji-id="{emoji}">✨</tg-emoji>'
        text = re.sub(
            r"^(?:<tg-emoji[^>]*>.*?</tg-emoji>|[^\s<]+)(?=\s+<b>)", lambda _: tag, text
        )
    if intro := style.get("intro"):
        updated = escape(intro) + "\n\n" + text
        if visible_length(updated) <= 1024:
            text = updated
    if visible_length(text) > 1024:
        text = base
    rules = style.get("buttons") or {}
    rows = []
    sort = False
    for row in buttons:
        group = []
        for b in row:
            rule = rules.get(control_key(b)) or {}
            if rule.get("hide"):
                continue
            patch = {}
            if label := rule.get("label"):
                label = label.replace("{label}", b.text)
                if visible_length(label) <= 64:
                    patch["text"] = label
            if emoji := rule.get("emoji"):
                patch["icon_custom_emoji_id"] = emoji
            rank = rule.get("order", 0)
            sort = sort or bool(rank)
            group.append((rank, b.model_copy(update=patch) if patch else b))
        if group:
            rows.append(group)
    if not sort:
        return text, [[b for _, b in row] for row in rows]
    ordered = iter(
        sorted((entry for row in rows for entry in row), key=lambda entry: entry[0])
    )
    return text, [[next(ordered)[1] for _ in row] for row in rows]


async def customized(d, screen, text, buttons):
    style = await setting(d, f"bot_screen:{screen}")
    caption, keyboard = presentation(text, buttons, style)
    return caption, keyboard, style if style.get("enabled", True) else {}


def photo_choice(screen, style):
    asset = style.get("asset", "")
    if asset and valid(screen, asset):
        return asset, "", None
    if data := style.get("photo"):
        jpg = base64.b64decode(data, validate=True)
        return "", hashlib.sha256(jpg).hexdigest(), BufferedInputFile(jpg, "screen.jpg")
    return "", "", None
