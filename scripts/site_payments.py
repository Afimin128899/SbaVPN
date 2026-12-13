"""Console equivalent of the owner-only site payment setup."""

import argparse
import asyncio
from decimal import Decimal

from fastapi import HTTPException
from pydantic import ValidationError

from backend.core import db, env, one, require
from backend.integrations.payments import currencies, units
from backend.schema import users
from backend.site_pricing import (
    SitePricing,
    credentials,
    payment_status,
    publish_prices,
)


async def setup(args):
    async with db.begin() as d:
        statuses = await payment_status(d)
        for row in statuses:
            print(
                row["method"],
                "· тарифов",
                row["plans"],
                "·",
                "включён" if row["enabled"] else "выключен",
                "· проверьте " + ", ".join(row["missing"])
                if row["missing"]
                else "· параметры заданы",
            )
        if args.markup is None:
            require(not args.apply, "Укажите --markup для настройки")
            return
        owner = env("ADMIN_IDS", "").split(",")[0].strip()
        require(owner.isdigit(), "Укажите владельца в ADMIN_IDS")
        user = await one(d, users, users.c.tg == int(owner), ~users.c.blocked)
        require(user, "Отправьте /start боту с первого аккаунта ADMIN_IDS")
        methods = args.methods or [
            row["method"]
            for row in statuses
            if not row["missing"] and (row["method"] != "wallet" or args.rub_per_usd)
        ]
        require(methods, "Нет настроенных способов оплаты сайта")
        policy = SitePricing(
            methods=methods,
            markup=args.markup,
            usdt_per_usd=args.usdt_per_usd,
            rub_per_usd=args.rub_per_usd,
        )
        summary = await publish_prices(d, user.id, policy, preview=True)
        for t in summary["plans"]:
            print(
                f"#{t['id']} {t['name']} · {t['days'] or '∞'} дн. · {t['devices']} устр."
            )
            for m in summary["methods"]:
                c = currencies[m]
                value = t["new"].get(m, t["prices"].get(m))
                if value:
                    print(
                        " ",
                        m,
                        Decimal(value) / units[c],
                        c,
                        "· новая цена" if m in t["new"] else "· сохранена",
                    )
                else:
                    print(" ", m, "· пропуск")
        if args.apply:
            policy.quote = summary["quote"]
            await publish_prices(d, user.id, policy, preview=False)
            print(
                "Включены",
                ", ".join(summary["methods"]),
                "· тарифов изменено",
                summary["updated"],
            )
        else:
            print("Предпросмотр. Для публикации повторите команду с --apply.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Способы оплаты сайта SbaVPN")
    parser.add_argument("--methods", nargs="+", choices=list(credentials))
    parser.add_argument("--markup", type=int)
    parser.add_argument(
        "--usdt-per-usd", help="Заданный продавцом коэффициент цены USDT к USD"
    )
    parser.add_argument("--rub-per-usd", help="Заданный продавцом курс ₽ за 1 USD")
    parser.add_argument("--apply", action="store_true")
    try:
        asyncio.run(setup(parser.parse_args()))
    except HTTPException as e:
        raise SystemExit(e.detail)
    except ValidationError:
        raise SystemExit("Проверьте наценку и курс выбранной валюты.")
