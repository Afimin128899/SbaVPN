"""One-shot update for the configured Telegram bot; never run on startup."""

import asyncio
import os
from io import BytesIO
from pathlib import Path

from aiogram import Bot
from aiogram.types import BufferedInputFile, InputProfilePhotoStatic
from PIL import Image

AVATAR = Path(__file__).resolve().parents[1] / "assets" / "01_avatar.png"


def upload():
    # Telegram requires a new JPEG upload. Keep the original file untouched.
    with Image.open(AVATAR) as source, BytesIO() as data:
        if source.width != source.height:
            raise SystemExit("Для аватара нужен квадратный файл.")
        source.convert("RGB").save(data, format="JPEG", quality=95, optimize=True)
        return InputProfilePhotoStatic(
            photo=BufferedInputFile(data.getvalue(), filename="avatar.jpg")
        )


async def main():
    expected = os.getenv("BOT_USERNAME", "").strip().lstrip("@").lower()
    token = os.getenv("BOT_TOKEN")
    if not expected or not token:
        raise SystemExit("Нужны BOT_USERNAME и BOT_TOKEN в настройках бота.")
    try:
        photo = upload()
        async with Bot(token) as bot:
            account = await bot.get_me()
            if (account.username or "").lower() != expected:
                raise SystemExit("Имя бота не совпадает с BOT_USERNAME. Отмена.")
            if not await bot.set_my_profile_photo(photo=photo):
                raise SystemExit("Telegram не подтвердил смену аватара.")
    except Exception as exc:
        # A failed HTTP request may include the bot credential in its URL.
        raise SystemExit(
            f"Смена аватара не подтверждена: {type(exc).__name__}."
        ) from None
    print(f"Аватар @{account.username} обновлён.")


if __name__ == "__main__":
    asyncio.run(main())
