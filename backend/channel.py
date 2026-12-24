"""Owner-only channel posts. Consume each preview once, before Telegram I/O."""

import json
from typing import Literal
from uuid import UUID, uuid4

from aiogram import Bot
from aiogram.exceptions import (
    TelegramAPIError,
    TelegramBadRequest,
    TelegramForbiddenError,
)
from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup, LinkPreviewOptions
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field, HttpUrl

from .auth import A, D
from .core import add, cache, env, require
from .schema import audit
from .trial import CHANNEL, CHANNEL_URL

router = APIRouter()


class ChannelPost(BaseModel):
    model_config = {"extra": "forbid", "str_strip_whitespace": True}
    body: str = Field(min_length=1, max_length=4096)
    button: str = Field(min_length=1, max_length=64)
    url: HttpUrl
    icon: Literal["bolt", "check", "gift", "crown", "key", "bell", ""] = ""


@router.post("/channel/preview")
async def preview(post: ChannelPost, u=A):
    require(
        post.url.scheme == "https" and not post.url.username and not post.url.password,
        "Укажите ссылку HTTPS без логина и пароля.",
    )
    token = uuid4()
    await cache.set(f"channel:{u.id}:{token}", post.model_dump_json(), ex=600)
    return dict(token=token, channel=CHANNEL, **post.model_dump())


@router.post("/channel/publish/{token}")
async def publish(token: UUID, d=D, u=A):
    raw = await cache.getdel(f"channel:{u.id}:{token}")
    require(raw, "Предпросмотр устарел или уже использован. Проверьте канал.", 409)
    post = ChannelPost.model_validate_json(raw)
    try:
        async with Bot(env("BOT_TOKEN")) as bot:
            icons = json.loads(await cache.get(f"icons:{bot.id}") or "{}")
            icon = icons.get(post.icon) if post.icon else None

            async def send(custom_id):
                button = InlineKeyboardButton(
                    text=post.button, url=str(post.url), icon_custom_emoji_id=custom_id
                )
                return await bot.send_message(
                    chat_id=CHANNEL,
                    text=post.body,
                    reply_markup=InlineKeyboardMarkup(inline_keyboard=[[button]]),
                    link_preview_options=LinkPreviewOptions(is_disabled=True),
                    request_timeout=10,
                )

            try:
                message = await send(icon)
            except TelegramBadRequest:
                if not icon:
                    raise
                message = await send(None)
    except (TelegramBadRequest, TelegramForbiddenError):
        raise HTTPException(
            502,
            "Telegram отклонил пост. Проверьте ссылку и право бота публиковать сообщения в канале.",
        ) from None
    except (TelegramAPIError, TimeoutError, OSError):
        raise HTTPException(
            502,
            "Нет подтверждения от Telegram. Проверьте канал перед повторной отправкой.",
        ) from None
    link = f"{CHANNEL_URL}/{message.message_id}"
    await add(d, audit, uid=u.id, action="channel_post", target=link)
    return {"link": link}
