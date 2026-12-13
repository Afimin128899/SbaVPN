"""Interactive setup from a trusted VPS console. Never issue subscriptions."""

import asyncio

from fastapi import HTTPException

from backend.admin import Action, act, import_catalog
from backend.core import add, db, env, one, require
from backend.integrations.hexpartners import ProviderError
from backend.schema import audit, tariffs, users


async def setup(ask=input):
    owner = env("ADMIN_IDS", "").split(",")[0].strip()
    require(owner.isdigit(), "Укажите Telegram ID владельца первым в ADMIN_IDS.")
    async with db.begin() as d:
        u = await one(d, users, users.c.tg == int(owner))
        require(
            u and not u.blocked, "Отправьте /start боту с первого аккаунта ADMIN_IDS."
        )
        plans = await import_catalog(d)
        await add(d, audit, uid=u.id, action="cli_import", target=str(len(plans)))
    print("Подходящих предложений HexPartners:", len(plans))
    print(
        "Новые тарифы сохранены выключенными. Enter пропускает тариф. Для завершения выбора введите q."
    )
    selected = []
    for t in sorted(plans, key=lambda t: (not t["trial"], t["days"], t["devices"])):
        if t["enabled"] or t["prices"] or t["discount"]:
            print("Уже настроен, пропускаем:", t["id"], t["name"])
            continue
        label = f"#{t['id']} {t['name']} · {t['days']} дн. · {t['devices']} устр."
        print(label, f"· себестоимость ${t['cost'] // 100}.{t['cost'] % 100:02d}")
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
    if ask("Опубликовать выбранные тарифы? [да/Enter] ").strip().lower() != "да":
        print("Публикация отменена. Черновики сохранены.")
        return
    async with db.begin() as d:
        for t, _, price in selected:
            current = await one(d, tariffs, tariffs.c.id == t["id"], lock=True)
            require(
                current and dict(current) == t, "Тариф изменился. Повторите настройку."
            )
            data = dict(t, enabled=True, prices={"stars": price} if price else {})
            await act("tariffs", Action(id=t["id"], data=data), d, u)
        if paid:
            await act("provider", Action(data={"name": "stars", "enabled": True}), d, u)
    print("Опубликовано:", len(selected), "· Откройте /buy в Telegram.")


if __name__ == "__main__":
    try:
        asyncio.run(setup())
    except ProviderError as e:
        raise SystemExit("HexPartners: " + e.code)
    except HTTPException as e:
        raise SystemExit(str(e.detail))
    except (KeyboardInterrupt, EOFError):
        raise SystemExit("Ввод прерван.")
