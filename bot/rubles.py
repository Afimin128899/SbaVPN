"""Private chat RUB wallet. Shares payment verification and orders with the site."""

from decimal import Decimal

from aiogram.types import InlineKeyboardButton as B

from backend.core import cache, env, one, require, reveal, setting
from backend.funding import funding, funding_options
from backend.integrations.payments import units
from backend.schema import topups
from backend.wallet import balance, display, minimum_rub, operators, request_topup

GATES = {"fx": "xrocket", "fu": "usdt", "ft": "ton", "fl": "lave"}
NAMES = {
    "xrocket": "xRocket · USDT",
    "usdt": "Crypto Pay · USDT",
    "ton": "Crypto Pay · TON",
    "lave": "Lave Pay · USD",
}


async def enabled(d):
    cfg = await setting(d, "rub_catalog")
    return cfg.get("enabled") and cfg.get("bot") is True


def rub(n):
    return display(n, None)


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
        pending = await one(
            d, topups, topups.c.uid == u.id, topups.c.status == "pending"
        )
        if pending:
            buttons.append([companion("Статус заявки", f"sbpinfo:{pending.id}")])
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
                buttons.append([companion("СБП · по заявке", f"sbprub:{n}")])
            if (await setting(d, "funding")).get(
                "manual_crypto", True
            ) and await operators(d, u.id):
                buttons.append(
                    [companion("Крипта через администратора", f"manual:{n}")]
                )
            for key, method in GATES.items():
                if method in options:
                    buttons.append([companion(NAMES[method], f"{key}:{n}")])
            if not buttons:
                text = "Сейчас способы пополнения недоступны. Обратитесь в поддержку."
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
