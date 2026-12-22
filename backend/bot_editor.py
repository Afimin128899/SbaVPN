"""Owner-controlled presentation overlays; Telegram action routing stays in code."""

import base64
import hashlib
import io
import json
from typing import Annotated

from fastapi import APIRouter, Request
from PIL import Image, ImageOps
from pydantic import BaseModel, Field, model_validator
from sqlalchemy.dialects.postgresql import insert

from .assets import images, manifest, valid
from .auth import A, D
from .core import edit, now, one, require, setting
from .schema import settings
from .security import admin_step_up, security_notice

editor = APIRouter()
SECTIONS = tuple(sorted(k for k in images if not k.startswith("icon_")))
SAFE_TITLES = {
    "home",
    "menu",
    "faq",
    "news",
    "about",
    "support",
    "subscriptions",
    "buy",
    "plans",
    "promo",
    "settings",
    "maintenance",
}
SAFE_BODIES = {"faq", "news", "about", "maintenance"}
OPTIONAL_BUTTONS = {"cb:news", "cb:referral", "cb:promo", "web:home"}
STATIC_LABELS = {
    "cb:buy",
    "cb:subscriptions",
    "cb:balance",
    "cb:promo",
    "cb:referral",
    "cb:profile",
    "cb:support",
    "cb:help",
    "cb:paysupport",
    "cb:fund",
    "cb:news",
    "cb:settings",
    "cb:login",
    "cb:menu",
    "cb:terms",
    "cb:toggle:alerts",
    "cb:toggle:traffic_alerts",
    "cb:toggle:access_alerts",
    "cb:toggle:marketing",
    "web:home",
    "web:terms",
    "web:offer",
    "web:privacy",
    "web:plans",
    "web:connect",
    "web:support",
    "web:history",
    "web:fund",
}
KNOWN_BUTTONS = tuple(
    sorted(
        STATIC_LABELS
        | {
            "cb:plan",
            "cb:order",
            "cb:term",
            "cb:category",
            "cb:sub",
            "cb:trial",
            "cb:devices",
            "cb:subqr",
            "cb:diagnose",
            "cb:guide",
            "cb:sync",
            "cb:connect",
            "cb:renewask",
            "cb:pack",
            "cb:history",
            "cb:ledger",
            "cb:refstats",
            "cb:refqr",
            "cb:reflist",
            "cb:refshare",
            "cb:rubpay",
            "cb:pay",
            "cb:upgrade",
            "cb:sbpinfo",
            "cb:manual",
            "cb:clear",
            "copy",
            "url",
        }
    )
)
Emoji = Annotated[str, Field(pattern=r"^(?:[0-9]{1,25})?$")]
ButtonKey = Annotated[
    str,
    Field(
        pattern=r"^(?:cb:[a-z_]{1,30}(?::(?:alerts|traffic_alerts|access_alerts|marketing))?|web:[a-z0-9_-]{1,30}|copy|url)$"
    ),
]


class ButtonRule(BaseModel):
    model_config = {"extra": "forbid"}
    label: str = Field("", max_length=64)
    emoji: Emoji = ""
    order: int = Field(0, ge=-200, le=200)
    hide: bool = False


class Screen(BaseModel):
    model_config = {"extra": "forbid"}
    enabled: bool = True
    heading: str = Field("", max_length=80)
    body: str = Field("", max_length=850)
    intro: str = Field("", max_length=180)
    emoji: Emoji = ""
    asset: str = Field("", max_length=80)
    keep_photo: bool = False
    upload: str = Field("", max_length=690000)
    buttons: dict[ButtonKey, ButtonRule] = Field(default_factory=dict, max_length=24)

    @model_validator(mode="after")
    def media_source(self):
        if sum(map(bool, (self.asset, self.keep_photo, self.upload))) > 1:
            raise ValueError("Выберите один источник изображения")
        return self


class Change(BaseModel):
    model_config = {"extra": "forbid"}
    version: str = Field(pattern=r"^[a-f0-9]{64}$")
    screen: Screen = Field(default_factory=Screen)
    reset: bool = False


def version(screen):
    return hashlib.sha256(
        json.dumps(screen, sort_keys=True, ensure_ascii=False).encode()
    ).hexdigest()


def jpeg(data):
    """Keep only a small, re-encoded image with no metadata or remote URL."""
    try:
        prefix, payload = data.split(",", 1)
        if prefix not in (
            "data:image/png;base64",
            "data:image/jpeg;base64",
            "data:image/webp;base64",
        ):
            raise ValueError
        raw = base64.b64decode(payload, validate=True)
        if len(raw) > 512000:
            raise ValueError
        with Image.open(io.BytesIO(raw)) as im:
            if (
                im.format not in ("PNG", "JPEG", "WEBP")
                or not 1 <= im.width * im.height <= 4000000
                or min(im.width, im.height) < 120
                or max(im.width, im.height) > min(im.width, im.height) * 5
            ):
                raise ValueError
            out = io.BytesIO()
            clean = ImageOps.exif_transpose(im).convert("RGB")
            clean.thumbnail((1200, 900))
            clean.save(out, "JPEG", quality=78, optimize=True)
            if out.tell() > 350000:
                raise ValueError
        return base64.b64encode(out.getvalue()).decode("ascii")
    except (ValueError, OSError, Image.DecompressionBombError):
        require(
            False, "Загрузите PNG, JPG или WebP до 500 КБ и от 120 × 120 пикселей", 422
        )


def validate_screen(section, body, previous):
    require(
        not body.heading or section in SAFE_TITLES,
        "Этот заголовок формируется из данных заказа",
        422,
    )
    require(
        not body.body or section in SAFE_BODIES,
        "Для этого экрана используйте вводный текст",
        422,
    )
    require(
        not body.asset or valid(section, body.asset),
        "Изображение не подходит для раздела",
        422,
    )
    for k, rule in body.buttons.items():
        require(
            not rule.hide or section in ("home", "profile") and k in OPTIONAL_BUTTONS,
            "Скрывать можно только дополнительные кнопки меню",
            422,
        )
        require(
            not rule.label or k in STATIC_LABELS or "{label}" in rule.label,
            "Для динамической кнопки сохраните исходное название через {label}",
            422,
        )
    result = body.model_dump(exclude={"keep_photo", "upload"})
    if body.upload:
        result["photo"] = jpeg(body.upload)
    elif body.keep_photo:
        require(previous.get("photo"), "Загруженное изображение уже удалено", 409)
        result["photo"] = previous["photo"]
    return result


@editor.get("/bot-editor")
async def index(d=D, u=A):
    default = await manifest(d)
    from .assets import files

    return [
        dict(
            section=k,
            default_asset=default[k],
            title_editable=k in SAFE_TITLES,
            body_editable=k in SAFE_BODIES,
            assets=sorted(name for name in files if valid(k, name)),
            button_keys=KNOWN_BUTTONS,
        )
        for k in SECTIONS
    ]


@editor.get("/bot-editor/{section}")
async def open_screen(section: str, d=D, u=A):
    require(section in SECTIONS, "Раздел не найден", 404)
    value = await setting(d, f"bot_screen:{section}")
    return {"version": version(value), "screen": value}


@editor.post("/bot-editor/{section}")
async def save(
    section: str, change: Change, req: Request, preview: bool = False, d=D, u=A
):
    require(section in SECTIONS, "Раздел не найден", 404)
    key = f"bot_screen:{section}"
    if not preview:
        await admin_step_up(u.id, req.headers.get("x-sba-otp", ""), "bot-editor")
        await d.execute(
            insert(settings)
            .values(created=now(), key=key, value={})
            .on_conflict_do_nothing(index_elements=["key"])
        )
    row = await one(d, settings, settings.c.key == key, lock=not preview)
    old = row.value if row else {}
    require(
        version(old) == change.version, "Раздел изменился. Откройте его заново.", 409
    )
    proposed = {} if change.reset else validate_screen(section, change.screen, old)
    if not preview:
        await edit(d, settings, row.id, value=proposed)
        await security_notice(
            d,
            u.id,
            "Сброс оформления бота" if change.reset else "Оформление бота",
            section,
        )
    return {"version": version(old if preview else proposed), "screen": proposed}
