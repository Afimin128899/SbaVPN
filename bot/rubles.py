"""Private chat RUB wallet. Shares payment verification and orders with the site."""

from decimal import Decimal

from aiogram.types import InlineKeyboardButton as B

from backend.core import cache, env, one, require, reveal, setting
from backend.funding import (
    PACKS,
    STAR_KOPECKS,
    funding,
    funding_options,
    stars_available,
)
from backend.integrations.payments import units
from backend.schema import topups
from backend.wallet import balance, display, minimum_rub, operators, request_topup

GATES = {"fx": "xrocket", "fu": "usdt", "ft": "ton", "fl": "lave"}
NAMES = {
    "xrocket": "xRocket · USDT",
    "usdt": "Crypto Pay @send · USDT",
    "ton": "Crypto Pay @send · TON",
    "lave": "Lave Pay · USD",
}


async def enabled(d):
    cfg = await setting(d, "rub_catalog")
    return cfg.get("enabled") and cfg.get("bot") is True


def rub(n):
    return display(n, None)


def star_count(kopecks):
    return (kopecks + STAR_KOPECKS - 1) // STAR_KOPECKS


def companion(text, key):
    return B(text=text, callback_data=key)


def primary(text, key):
    require(len(key.encode()) <= 64)
    return B(text=text, callback_data=key, style="primary")


def invoice_price(n, cur):
    return f"{Decimal(n) / units[cur]:f} {cur}"


def parse_amount(value, minimum=10):
    value = value.strip()
    require(
        value.isascii()
        and value.isdigit()
        and len(value) <= 6
        and minimum <= int(value) <= 100000,
        f"Введите целое число от {minimum} до 100 000 ₽. Для повторного ввода нажмите /fund.",
    )
    return int(value)


async def screen(d, u, p, args):
    require(await enabled(d), "Пополнение в чате отключено")
    minimum = await minimum_rub(d)
    buttons = []
    title = "Пополнить баланс"
    section = "payment"
    back = "balance"
    if p == "fund":
        text = f"На балансе {rub(await balance(d, u.id))}\n\nВыберите сумму в рублях или введите свою."
        channels = ["СБП через администратора"] if env("SBP_INSTRUCTIONS") else []
        available = await funding_options(d)
        channels.extend(label for method, label in NAMES.items() if method in available)
        if channels:
            text += "\n\nПосле выбора суммы доступны\n" + "\n".join(
                "• " + name for name in channels
            )
        presets = sorted(
            {
                minimum,
                *(n for n in (10, 50, 100, 300, 500, 1000, 2000, 5000) if n >= minimum),
            }
        )
        for i in range(0, len(presets), 2):
            buttons.append(
                [companion(f"{n} ₽", f"sum:{n}") for n in presets[i : i + 2]]
            )
        buttons.append([companion("Другая сумма", "customrub")])
        if await stars_available(d):
            buttons.append([companion("Telegram Stars", "starpack")])
        pending = await one(
            d, topups, topups.c.uid == u.id, topups.c.status == "pending"
        )
        if pending:
            buttons.append([companion("Статус заявки", f"sbpinfo:{pending.id}")])
    elif p == "starpack":
        require(await stars_available(d), "Пополнение Stars сейчас недоступно")
        if args:
            require(
                len(args) == 1
                and args[0].isascii()
                and args[0].isdigit()
                and len(args[0]) <= 6
            )
            result = await funding(d, u.id, "stars", int(args[0]), bot=True, chat=True)
            return result["ref"]
        title = "Telegram Stars"
        text = f"1 ⭐ = {rub(STAR_KOPECKS)}\n\nВыберите пакет. После подтверждения Telegram сумма поступит на ваш баланс в рублях."
        packs = sorted(
            {
                star_count(minimum * 100),
                *(n for n in PACKS if n * STAR_KOPECKS >= minimum * 100),
            }
        )
        for n in packs:
            if n * STAR_KOPECKS <= 10000000:
                buttons.append(
                    [companion(f"{n} ⭐ → {rub(n * STAR_KOPECKS)}", f"starpack:{n}")]
                )
        if not buttons:
            text = "Для текущих лимитов пополнения нет подходящих пакетов Stars."
        back = "fund"
    elif p == "customrub":
        await cache.set("input:" + str(u.id), "customrub", ex=180)
        text = f"Отправьте сумму от {minimum} до 100 000 ₽ одним сообщением без копеек. Ввод доступен 3 минуты."
        back = "fund"
    elif p == "sbpinfo":
        require(args and args[0].isdigit())
        t = await one(d, topups, topups.c.id == int(args[0]), topups.c.uid == u.id)
        require(t, "Заявка не найдена")
        title = f"СБП · заявка №{t.id}"
        section = "sbp"
        text = f"Сумма {rub(t.amount)}\n\n"
        if t.method == "crypto":
            title = f"Крипта · заявка №{t.id}"
            section = "crypto"
        if t.method == "crypto" and t.status == "pending":
            if t.invoice:
                text += "Сверьте сумму и валюту перед оплатой. После перевода дождитесь проверки администратора."
                buttons.append(
                    [B(text="Оплатить счёт", url=reveal(t.invoice), style="primary")]
                )
            else:
                text += (
                    "Заявка отправлена администратору. Здесь появится кнопка оплаты."
                )
            buttons.append([companion("Обновить статус", f"sbpinfo:{t.id}")])
        elif t.status == "pending":
            text += (
                "Ожидает проверки. Если уже перевели деньги, не платите повторно. Баланс обновится после проверки выписки.\n\n"
                + (env("SBP_INSTRUCTIONS") or "Уточните реквизиты в поддержке.")
            )
            buttons.append([companion("Обновить статус", f"sbpinfo:{t.id}")])
        else:
            text += (
                ("Зачислено" if t.status == "approved" else "Отклонено")
                + "\n"
                + t.comment
            )
    else:
        require(args)
        n = parse_amount(args[0], minimum)
        back = f"sum:{n}"
        if p == "sum":
            title = "Способ пополнения"
            back = "fund"
            text = f"Зачислим {n} ₽. Выберите способ оплаты."
            options = await funding_options(d)
            if env("SBP_INSTRUCTIONS"):
                buttons.append([companion("СБП через администратора", f"sbprub:{n}")])
            if (await setting(d, "funding")).get(
                "manual_crypto", True
            ) and await operators(d, u.id):
                buttons.append(
                    [companion("Крипта через администратора", f"manual:{n}")]
                )
            for key, method in GATES.items():
                if method in options:
                    buttons.append([companion(NAMES[method], f"{key}:{n}")])
            stars = star_count(n * 100)
            if stars * STAR_KOPECKS <= 10000000 and await stars_available(d):
                buttons.append(
                    [
                        companion(
                            f"Telegram Stars · {stars} ⭐ → {rub(stars * STAR_KOPECKS)}",
                            f"starpack:{stars}",
                        )
                    ]
                )
                text += f"\n\n1 ⭐ = {rub(STAR_KOPECKS)}. При оплате Stars зачислим {rub(stars * STAR_KOPECKS)} за {stars} ⭐."
            if not buttons:
                text = "Сейчас способы пополнения в рублях недоступны. Обратитесь в поддержку."
        elif p == "manual":
            title = "Крипта через администратора"
            section = "crypto"
            text = f"Зачислим {n} ₽. Администратор подготовит счёт. Оплачивайте только после проверки суммы и валюты."
            buttons.append([primary("Запросить счёт", f"requestcrypto:{n}")])
        elif p == "requestcrypto":
            i = await request_topup(d, u.id, n * 100, "crypto")
            return await screen(d, u, "sbpinfo", [str(i)])
        elif p == "sbprub":
            require(env("SBP_INSTRUCTIONS"), "СБП недоступна")
            title = "Пополнение через СБП"
            section = "sbp"
            text = f"Сумма {n} ₽. После создания заявки появятся реквизиты. Администратор проверит перевод по выписке."
            buttons.append([primary("Создать заявку", f"sbpcreate:{n}")])
        elif p == "sbpcreate":
            i = await request_topup(d, u.id, n * 100)
            return await screen(d, u, "sbpinfo", [str(i)])
        else:
            method = GATES[p]
            require(len(args) in (1, 2))
            section = "crypto" if method != "lave" else "card"
            quote = args[1] if len(args) == 2 else ""
            v = await funding(d, u.id, method, n * 100, quote=quote, chat=True)
            if "ref" in v:
                return v["ref"]
            title = NAMES[method]
            text = f"На баланс · {n} ₽\nК оплате · {invoice_price(v['amount'], v['currency'])}\n\nПодтвердите сумму. После оплаты касса автоматически сообщит результат."
            buttons.append([primary("Создать счёт", f"{p}:{n}:{v['quote']}")])
    buttons.append([companion("Поддержка", "paysupport")])
    return title, text, buttons, back, section


async def diagnostics(d):
    from sqlalchemy import select

    from backend.funding import conversion
    from backend.integrations.payments import configured
    from backend.schema import providers
    from backend.site_pricing import missing_keys

    active = set(await d.scalars(select(providers.c.name).where(providers.c.enabled)))
    options = await funding_options(d)
    lines = [
        "Пополнения в боте · "
        + ("включены" if await enabled(d) else "рублёвый режим чата отключён")
    ]
    for method, label in NAMES.items():
        missing = (
            missing_keys(method)
            if method != "ton"
            else ([] if configured(method) else ["CRYPTO_TOKEN"])
        )
        if not conversion(method):
            missing.append(
                "TOPUP_TON_PER_USD" if method == "ton" else "TOPUP_USDT_PER_USD"
            )
        if method not in active:
            missing.append("касса выключена")
        if "wallet" not in active:
            missing.append("wallet выключен")
        if not missing and method not in options:
            missing.append("проверьте курс ЦБ")
        lines.append(label + " · " + (", ".join(missing) or "настроено"))
    lines.append(
        "Stars · "
        + (
            "настроено"
            if await stars_available(d)
            else "проверьте stars, wallet и рублёвые цены"
        )
    )
    owners = await operators(d, 0)
    lines.append(
        "СБП через администратора · "
        + (
            "нужна SBP_INSTRUCTIONS"
            if not env("SBP_INSTRUCTIONS")
            else "настроено"
            if owners
            else "нет владельца для проверки"
        )
    )
    manual = (await setting(d, "funding")).get("manual_crypto", True)
    lines.append(
        "Крипта вручную · "
        + (
            "выключена"
            if not manual
            else "нужен владелец"
            if not owners
            else "доступна при наличии другого владельца для проверки заявки"
        )
    )
    return "\n".join(lines)
