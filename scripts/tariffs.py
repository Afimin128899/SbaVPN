"""Interactive setup from a trusted VPS console. Never issue subscriptions."""

import argparse
import asyncio

from fastapi import HTTPException

from backend.admin import Action, act, import_catalog
from backend.core import add, db, env, one, require
from backend.integrations.hexpartners import ProviderError
from backend.schema import audit, tariffs, users


def stars_price(cents, markup):
    # Telegram developer reward = 13 thousandths of a dollar per Star.
    # cents * (100 + markup) / 10000 USD, rounded up to whole Stars.
    require(cents > 0 and 0 <= markup <= 1000, "Проверьте себестоимость и наценку.")
    price = (cents * (100 + markup) + 129) // 130
    require(price <= 10000, "Цена превышает лимит мастера в 10000 Stars.")
    return price


async def setup(ask=input, *, markup=None, include_trial=False):
    owner = env("ADMIN_IDS", "").split(",")[0].strip()
    require(owner.isdigit(), "Укажите Telegram ID владельца первым в ADMIN_IDS.")
    async with db.begin() as d:
        u = await one(d, users, users.c.tg == int(owner))
        require(
            u and not u.blocked, "Отправьте /start боту с первого аккаунта ADMIN_IDS."
        )
        plans = await import_catalog(d, reprice=markup is not None)
        await add(d, audit, uid=u.id, action="cli_import", target=str(len(plans)))
    print("Подходящих предложений HexPartners:", len(plans))
    if markup is None:
        print(
            "Новые тарифы сохранены выключенными. Enter пропускает тариф. Для завершения выбора введите q."
        )
    else:
        print(
            f"Публикация платных тарифов с наценкой {markup}% при вознаграждении $0.013 за Star."
        )
    selected = []
    for t in sorted(plans, key=lambda t: (not t["trial"], t["days"], t["devices"])):
        if markup is not None:
            if (
                (t["trial"] and not include_trial)
                or t["discount"]
                or (not t["enabled"] and t["prices"])
            ):
                print(
                    "Пропуск пробного, скидочного или ранее отключённого тарифа:",
                    t["id"],
                )
                continue
        elif t["enabled"] or t["prices"] or t["discount"]:
            print("Уже настроен, пропускаем:", t["id"], t["name"])
            continue
        period = f"{t['days']} дн." if t["days"] else "Навсегда"
        label = f"#{t['id']} {t['name']} · {period} · {t['devices']} устр."
        cost = t.get("quoted_cost", t["cost"])
        print(label, f"· себестоимость ${cost // 100}.{cost % 100:02d}")
        if markup is not None:
            selected.append((t, label, 0 if t["trial"] else stars_price(cost, markup)))
            continue
        while True:
            value = (
                ask(
                    "Включить пробный период? [да/Enter] "
                    if t["trial"]
                    else "Цена в Telegram Stars или Enter: "
                )
                .strip()
                .lower()
            )
            if value in ("", "q"):
                break
            if (
                value == "да"
                if t["trial"]
                else value.isascii()
                and value.isdigit()
                and len(value) <= 5
                and 1 <= int(value) <= 10000
            ):
                selected.append((t, label, 0 if t["trial"] else int(value)))
                break
            print(
                "Введите да или Enter."
                if t["trial"]
                else "Введите целое число от 1 до 10000."
            )
        if value == "q":
            break
    if not selected:
        print("Публикация не выполнялась.")
        return
    for _, label, price in selected:
        print(label, price, "⭐" if price else "· бесплатно")
    paid = any(price for _, _, price in selected)
    if paid:
        require(env("BOT_TOKEN"), "Не задан BOT_TOKEN.")
        print("Включится метод Stars для всех активных тарифов с ценой в Stars.")
    if (
        markup is None
        and ask("Опубликовать выбранные тарифы? [да/Enter] ").strip().lower() != "да"
    ):
        print("Публикация отменена. Черновики сохранены.")
        return
    async with db.begin() as d:
        for t, _, price in selected:
            cost = t.pop("quoted_cost", t["cost"])
            current = await one(d, tariffs, tariffs.c.id == t["id"], lock=True)
            require(
                current and dict(current) == t, "Тариф изменился. Повторите настройку."
            )
            data = dict(
                t,
                cost=cost,
                enabled=True,
                prices={**t["prices"], "stars": price} if price else {},
            )
            await act("tariffs", Action(id=t["id"], data=data), d, u)
        if paid:
            await act("provider", Action(data={"name": "stars", "enabled": True}), d, u)
    print("Опубликовано:", len(selected), "· Откройте /buy в Telegram.")


if __name__ == "__main__":
    try:
        parser = argparse.ArgumentParser()
        parser.add_argument(
            "--markup",
            type=int,
            help="Сразу опубликовать платные тарифы Stars с указанной наценкой в процентах",
        )
        parser.add_argument(
            "--include-trial",
            action="store_true",
            help="Вместе с --markup включить доступный пробный тариф",
        )
        args = parser.parse_args()
        asyncio.run(setup(markup=args.markup, include_trial=args.include_trial))
    except ProviderError as e:
        raise SystemExit("HexPartners: " + e.code)
    except HTTPException as e:
        raise SystemExit(str(e.detail))
    except (KeyboardInterrupt, EOFError):
        raise SystemExit("Ввод прерван.")
