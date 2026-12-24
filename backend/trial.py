"""Telegram membership is required only when claiming a trial."""

from aiogram import Bot
from aiogram.exceptions import TelegramAPIError
from fastapi import HTTPException

from backend.core import env

CHANNEL = "@SbaVPNOfficial"
CHANNEL_URL = "https://t.me/" + CHANNEL[1:]


class TrialMembershipError(HTTPException):
    pass


async def require_membership(tg: int):
    try:
        async with Bot(env("BOT_TOKEN")) as bot:
            member = await bot.get_chat_member(
                chat_id=CHANNEL, user_id=tg, request_timeout=5
            )
    except (TelegramAPIError, TimeoutError, OSError):
        raise TrialMembershipError(
            503, "Не удалось проверить подписку. Попробуйте ещё раз через минуту."
        ) from None
    if member.status in {"member", "administrator", "creator"} or (
        member.status == "restricted" and member.is_member
    ):
        return
    raise TrialMembershipError(
        403,
        f"Для пробного доступа подпишитесь на {CHANNEL}, затем повторите активацию.",
    )
