from datetime import UTC, datetime
from decimal import Decimal

from aiogram.types import InlineKeyboardButton as B
from aiogram.types import WebAppInfo

from backend.core import env, now, reveal


def period(days):
    return f"{days} дн." if days else "Навсегда"


def traffic(n):
    if not n:
        return "—"
    return f"{Decimal(n) / 2**30:.2f}".rstrip("0").rstrip(".") + " ГБ"


def price(t):
    return t["prices"]["stars"] * (100 - t["discount"]) // 100


def details(t):
    return f"├ Устройств · {t['devices']}\n└ Лимитный трафик · {traffic(t['traffic'])}"


def shop(plans, days=None):
    rows = []
    paid = [t for t in plans if not t["trial"] and t["prices"].get("stars")]
    terms = sorted({t["days"] for t in paid if t["days"]})
    forever = [t for t in paid if not t["days"]]
    if days is None:
        text = []
        for t in plans:
            if t["trial"]:
                text.append(f"Пробный доступ · {period(t['days'])}\n{details(t)}")
                rows.append(
                    [
                        B(
                            text=f"Попробовать бесплатно · {period(t['days'])}",
                            callback_data=f"plan:{t['id']}",
                        )
                    ]
                )
        if terms:
            text.append(
                "На срок\nВыберите срок, затем сравните пакеты по числу устройств и трафику. Продлить доступ можно в «Моих подписках»."
            )
        if forever:
            text.append(
                "Навсегда\nОдин платёж без продления. Пакет лимитного трафика не сгорает со временем."
            )
        if terms or forever:
            actions = []
            if terms:
                actions.append(B(text="На срок", callback_data="terms"))
            if forever:
                actions.append(B(text="Навсегда", callback_data="term:0"))
            rows.append(actions)
        return "Покупка подписки", "\n\n".join(text), rows, None
    if days == "terms":
        choices = [
            B(
                text=f"{period(n)} · от {min(price(t) for t in paid if t['days'] == n)} ⭐",
                callback_data=f"term:{n}",
            )
            for n in terms
        ]
        return (
            "На какой срок подключить VPN?",
            "Цены указаны за весь период. На следующем шаге выберите количество устройств.",
            [choices[i : i + 2] for i in range(0, len(choices), 2)],
            "buy",
        )
    options = sorted(
        (t for t in paid if t["days"] == days), key=lambda t: (t["devices"], price(t))
    )
    lines = []
    for t in options:
        name = t["name"][:26]
        lines.append(
            f"• {name} · {t['devices']} устр. · {traffic(t['traffic'])} · {price(t)} ⭐"
        )
        featured = "премиум" in name.lower()
        label = (
            "Оформить"
            if not days and len(options) == 1
            else f"{name} · {t['devices']} устр."
        )
        rows.append(
            [
                B(
                    text=f"{label} · {price(t)} ⭐",
                    callback_data=f"plan:{t['id']}",
                    style="primary" if featured or not days else None,
                )
            ]
        )
    if not days and len(options) == 1:
        t = options[0]
        return (
            "Подписка «Навсегда»",
            f"Оплатите один раз. У подписки нет даты окончания.\n\n{details(t)}\n\nНа обычных серверах трафик безлимитный. На лимитных расходуется пакет без срока действия.\n\nСтоимость · {price(t)} ⭐",
            rows,
            "buy",
        )
    return (
        f"Тарифы · {period(days)}",
        "Выберите вариант\n\n"
        + "\n".join(lines)
        + "\n\nГБ — пакет для лимитных серверов. На обычных серверах трафик безлимитный.",
        rows,
        "terms" if days else "buy",
    )


def activation(s, t, renew):
    title = (
        "Подписка продлена"
        if renew
        else "Пробный период активирован"
        if t.trial
        else "Подписка активирована"
    )
    until = (
        datetime.fromtimestamp(s.end, UTC).strftime("%d.%m.%Y %H:%M UTC")
        if t.days
        else "Бессрочно"
    )
    rows = []
    lead = "Откройте раздел устройств для настройки подключения."
    if s.transition:
        lead = "Завершите переход на новую сеть в разделе устройств."
    elif s.link and s.status == "active" and s.end > now():
        lead = "Доступ готов. Подключите устройство по личной ссылке."
        rows.append([B(text="Подключить VPN", url=reveal(s.link), style="primary")])
    if t.trial:
        rows.append([B(text="Выбрать тариф", callback_data="buy")])
    rows.extend(
        [
            [
                B(
                    text="Устройства",
                    web_app=WebAppInfo(url=env("MINI_APP_URL") + "?page=connect"),
                )
            ],
            [B(text="К подпискам", callback_data="subscriptions")],
        ]
    )
    return (
        f"{title}\n\n{lead}\n\n• Тариф · {t.name}\n• Устройств · {s.devices}\n• Лимитный трафик · {traffic(t.traffic)}\n• Срок · {until}",
        rows,
    )
