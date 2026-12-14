"""Activate selected top-up methods without recalculating tariff prices."""

import asyncio
import sys

from backend.core import db, env, one
from backend.funding import conversion, funding_options
from backend.schema import users
from backend.site_pricing import missing_keys
from backend.wallet import operators, refresh_rate
from bot.rubles import diagnostics
from scripts.rubles import activate


async def validate(d, selected):
    if not selected or not set(selected) <= {"sbp", "xrocket", "usdt", "ton"}:
        raise SystemExit("Укажите способ пополнения")
    owners = await operators(d, 0)
    if "sbp" in selected and not owners:
        raise SystemExit(
            "Нужен активный владелец. После /start выполните docker compose exec backend python -m scripts.admin ВАШ_TELEGRAM_ID"
        )
    if "sbp" in selected and not (env("SBP_INSTRUCTIONS") or "").strip():
        raise SystemExit("Не заполнены реквизиты СБП")
    for method in set(selected) - {"sbp"}:
        missing = missing_keys("usdt" if method == "ton" else method)
        if missing:
            raise SystemExit(", ".join(missing))
        if not conversion(method):
            raise SystemExit("Проверьте коэффициент для " + method)
    tg = (env("ADMIN_IDS") or "").split(",")[0].strip()
    owner = (
        await one(d, users, users.c.tg == int(tg), ~users.c.blocked)
        if tg.isdigit()
        else None
    )
    if not owner:
        raise SystemExit("Проверьте ADMIN_IDS и выполните /start с первого аккаунта")
    return owner.id


async def main(mode, *selected):
    async with db.begin() as d:
        if mode in ("preflight", "enable"):
            uid = await validate(d, selected)
            if mode == "preflight":
                return
            ready = ["wallet", *(m for m in selected if m != "sbp")]
            await activate(d, uid, ready, True)
            if len(ready) > 1 and not set(ready[1:]) <= set(await funding_options(d)):
                try:
                    await refresh_rate()
                except Exception:
                    print(
                        "Не удалось получить курс ЦБ. Криптокассы появятся после обновления курса."
                    )
        elif mode != "check":
            raise SystemExit("Неверный режим")
        print(await diagnostics(d))
        base = (env("API_URL") or "https://" + env("DOMAIN") + "/api").rstrip("/")
        print(
            "Вебхуки для кабинетов касс\nxRocket",
            base + "/hooks/xrocket",
            "\nCrypto Pay",
            base + "/hooks/crypto",
        )


if __name__ == "__main__":
    asyncio.run(main(*sys.argv[1:]))
