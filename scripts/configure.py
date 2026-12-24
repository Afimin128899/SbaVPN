"""First installation only. No shell evaluation of operator input."""

import getpass
import os
import re
import secrets
import tempfile
from pathlib import Path


def read(label, pattern=None, optional=False, secret=False):
    while True:
        v = (getpass.getpass if secret else input)(label + " → ").strip()
        if not v and optional:
            return ""
        if (
            v
            and not any(x in v for x in ("'", "\r", "\n", "\\", "\x00"))
            and (not pattern or re.fullmatch(pattern, v))
        ):
            return v
        print(
            "Проверьте значение. Не используйте обратную косую черту и одинарную кавычку."
        )


def configure():
    target = Path(".env")
    if target.is_symlink():
        raise SystemExit("Недопустимая ссылка .env")
    if target.exists():
        print(
            "Сохранена существующая .env. Для изменения параметров используйте sudoedit .env."
        )
        return
    values = {}
    values["DOMAIN"] = (
        read(
            "Домен без схемы и порта [sbandsub.space]",
            r"(?:[a-zA-Z0-9][a-zA-Z0-9-]*\.)+[a-zA-Z]{2,}",
            optional=True,
        ).lower()
        or "sbandsub.space"
    )
    if values["DOMAIN"] == "bot.sbandsub.space":
        values["DOMAIN"] = "sbandsub.space"
    values["ACME_EMAIL"] = read("Email для сертификата", r"[^\s@]+@[^\s@]+\.[^\s@]+")
    values["BOT_USERNAME"] = read("Имя бота без @", r"[A-Za-z0-9_]{5,32}")
    values["BOT_TOKEN"] = read("BotFather token", r"\d+:[A-Za-z0-9_-]+", secret=True)
    values["ADMIN_IDS"] = read("Ваш Telegram ID", r"[1-9]\d{0,18}")
    values["APP_SECRET"] = secrets.token_hex(36)
    values["POSTGRES_PASSWORD"] = secrets.token_hex(36)
    print("Дальше можно пропускать поля клавишей Enter. Продажи включаются в панели.")
    for key, title in [
        ("VPN_API_KEY", "HexPartners API key"),
        ("HEXPARTNERS_WEBHOOK_SECRET", "Секрет подписей HexPartners"),
        ("XROCKET_TOKEN", "xRocket Pay Bearer token"),
        ("LAVE_API_KEY", "Lave Pay API key"),
        ("CRYPTO_TOKEN", "Crypto Pay token"),
    ]:
        values[key] = read(title, optional=True, secret=True)
        if key == "XROCKET_TOKEN" and values[key]:
            values["XROCKET_WEBHOOK_SECRET"] = read(
                "Секрет вебхуков xRocket", secret=True
            )
            values["XROCKET_TESTNET"] = read(
                "Сеть xRocket (1 тестовая, 0 основная)", "[01]"
            )
        if key == "LAVE_API_KEY" and values[key]:
            values["LAVE_WEBHOOK_SECRET"] = read(
                "Секрет вебхуков Lave Pay", secret=True
            )
            values["LAVE_HOST"] = read(
                "Домен Lave Pay (laveshka.io или laveshka.org)", r"laveshka\.(io|org)"
            )
    values["SBP_INSTRUCTIONS"] = read(
        "Реквизиты СБП для показа клиенту после создания заявки", optional=True
    )
    values["BACKUP_AGE_RECIPIENT"] = read(
        "Публичный ключ age1… для копий",
        r"age1[023456789acdefghjklmnpqrstuvwxyz]{58}",
        True,
    )
    if values["BACKUP_AGE_RECIPIENT"]:
        values["BACKUP_OWNER_ID"] = values["ADMIN_IDS"]
    lines = []
    for line in Path(".env.example").read_text().splitlines():
        key = line.partition("=")[0]
        if key in values:
            value = values[key]
            if any(x in value for x in (" ", "$", "#")):
                value = "'" + value + "'"
            line = key + "=" + value
        lines.append(line)
    with tempfile.NamedTemporaryFile(mode="w", dir=".", delete=False) as f:
        f.write("\n".join(lines) + "\n")
    try:
        os.link(f.name, target)
    finally:
        Path(f.name).unlink()


if __name__ == "__main__":
    configure()
