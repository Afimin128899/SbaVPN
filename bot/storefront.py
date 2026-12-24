from decimal import Decimal
from html import escape

from aiogram.types import CopyTextButton, WebAppInfo
from aiogram.types import InlineKeyboardButton as B

from backend.access import access_open, deadline, renewable
from backend.connect import profile_links
from backend.core import env, now


def period(days):
    return {0: "Навсегда", 30: "1 месяц", 90: "3 месяца", 180: "6 месяцев"}.get(
        days, f"{days} дн."
    )


def shop_caption(text):
    """Emphasize section and plan names without treating catalog text as HTML."""
    output = []
    for line in text[:960].splitlines():
        if line.startswith("• "):
            name, sep, rest = line[2:].partition(" · ")
            output.append(f"• <b>{escape(name)}</b>{sep}{escape(rest)}")
        elif line in ("На срок", "Навсегда") or line.startswith("Пробный доступ · "):
            output.append(f"<b>{escape(line)}</b>")
        else:
            output.append(escape(line))
    return "\n".join(output)


def traffic(n):
    if not n:
        return "—"
    return f"{Decimal(n) / 2**30:.2f}".rstrip("0").rstrip(".") + " ГБ"


def price(t):
    return (
        t["prices"].get("wallet", t["prices"].get("stars", 0))
        * (100 - t["discount"])
        // 100
    )


def price_label(t):
    if "wallet" in t["prices"]:
        return (
            f"{Decimal(price(t)) / 100:.2f}".rstrip("0").rstrip(".").replace(".", ",")
            + " ₽"
        )
    return f"{price(t)} ⭐"


def details(t):
    return f"├ Устройств · {t['devices']}\n└ Белые списки · {traffic(t['traffic'])}"


def short_name(name):
    return name if len(name) <= 16 else name[:15] + "…"


def categories(plans):
    """Use one real plan id as the handle. No catalog names in callback_data."""
    grouped = {}
    for plan in plans:
        if plan["days"]:
            key = " ".join(plan["name"].split()).casefold()
            grouped.setdefault(key, []).append(plan)
    return sorted(
        grouped.values(),
        key=lambda group: (
            min(t.get("position", 0) for t in group),
            min(t["devices"] for t in group),
        ),
    )


def category_screen(group):
    if not group:
        return "", "", [], "buy"
    options = sorted(group, key=lambda t: (t["days"], t["devices"], price(t)))
    name = " ".join(options[0]["name"].split())[:36]
    lines, rows = [], []
    for t in options:
        term = period(t["days"])
        lines.append(
            f"• {term} · {t['devices']} устр. · {traffic(t['traffic'])} · {price_label(t)}"
        )
        rows.append(
            [
                B(
                    text=f"{term} · {price_label(t)} · {t['devices']} устр.",
                    callback_data=f"plan:{t['id']}:0:category",
                )
            ]
        )
    return (
        f"{name} · Выберите срок",
        "\n".join(lines)
        + "\n\nЦена указана за весь срок. ГБ — пакет трафика для белых списков.",
        rows,
        "buy",
    )


def shop(plans, days=None, *, category=None):
    rows = []
    paid = [t for t in plans if not t["trial"] and price(t)]
    terms = sorted({t["days"] for t in paid if t["days"]})
    forever = [t for t in paid if not t["days"]]
    if category is not None:
        group = next(
            (g for g in categories(paid) if any(t["id"] == category for t in g)),
            None,
        )
        return category_screen(group)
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
            text.append("Выберите тариф по числу устройств, затем срок подписки.")
        if forever:
            text.append(
                "Навсегда\nОплатите один раз. Подписка и пакет трафика для белых списков действуют без ограничения по времени."
            )
        if forever:
            rows.append([B(text="Навсегда", callback_data="term:0")])
        for group in categories(paid):
            name = " ".join(group[0]["name"].split())
            numbers = sorted({t["devices"] for t in group})
            devices = (
                str(numbers[0]) if len(numbers) == 1 else f"{numbers[0]}–{numbers[-1]}"
            )
            cheapest = price_label(min(group, key=price))
            rows.append(
                [
                    B(
                        text=f"{short_name(name)} · от {cheapest} · {devices} устр.",
                        callback_data=f"category:{group[0]['id']}",
                        style="primary" if "премиум" in name.lower() else None,
                    )
                ]
            )
        return "Покупка подписки", "\n\n".join(text), rows, None
    if days == "terms":
        choices = [
            B(
                text=f"{period(n)} · от {price_label(min((t for t in paid if t['days'] == n), key=price))}",
                callback_data=f"term:{n}",
            )
            for n in terms
        ]
        return (
            "На какой срок подключить VPN?",
            "Стоимость указана за весь срок. Выберите период, чтобы сравнить тарифы.",
            [[choice] for choice in choices],
            "buy",
        )
    options = sorted(
        (t for t in paid if t["days"] == days), key=lambda t: (t["devices"], price(t))
    )
    lines = []
    for t in options:
        name = " ".join(t["name"].split())[:36]
        lines.append(
            f"• {name} · {t['devices']} устр. · {traffic(t['traffic'])} · {price_label(t)}"
        )
        featured = "премиум" in name.lower()
        short = short_name(name)
        label = (
            f"Оформить · {price_label(t)}"
            if not days and len(options) == 1
            else f"{short} · {price_label(t)} · {t['devices']} устр."
        )
        rows.append(
            [
                B(
                    text=label,
                    callback_data=f"plan:{t['id']}",
                    style="primary" if featured or not days else None,
                )
            ]
        )
    if not days and len(options) == 1:
        t = options[0]
        return (
            "Подписка «Навсегда»",
            f"Оплатите один раз. У подписки нет даты окончания.\n\n{details(t)}\n\nНа обычных серверах трафик безлимитный. Для белых списков расходуется пакет без срока действия.\n\nСтоимость · {price_label(t)}",
            rows,
            "buy",
        )
    return (
        f"Тарифы · {period(days)}",
        (f"Срок действия · {days} дн.\n\n" if days else "Выберите тариф\n\n")
        + "\n".join(lines)
        + "\n\nГБ — пакет для белых списков. На обычных серверах трафик безлимитный.",
        rows,
        "terms" if days else "buy",
    )


def link_buttons(sid, link, *, include_guide=True, allow_qr=True):
    if not link:
        return []
    rows = []
    controls = []
    if len(link) <= 256:
        rows.append([B(text="Скопировать ссылку", copy_text=CopyTextButton(text=link))])
    if allow_qr and len(link.encode()) <= 1024:
        controls.append(B(text="Мой QR-код", callback_data=f"subqr:{sid}"))
    if include_guide:
        controls.append(B(text="Инструкция", callback_data=f"guide:{sid}"))
    if controls:
        rows.append(controls)
    return rows


def activation(s, t, renew, *, allow_traffic=False):
    title = (
        "Подписка продлена"
        if renew
        else "Пробный период активирован"
        if t.trial
        else "Подписка активирована"
    )
    until = deadline(s.end) if t.days else "Бессрочно"
    rows = []
    active = access_open(s.status, s.end, now())
    lead = "Откройте раздел устройств для настройки подключения."
    if s.transition:
        lead = "Для перехода обновите профиль по прежней ссылке в VPN-приложении. Затем нажмите «Подключить VPN», чтобы проверить переход."
    elif s.link and active:
        lead = "Выберите Happ, INCY или v2RayTun на экране подключения. Там же вы увидите привязанные устройства."
    if active and (s.transition or s.link):
        rows.append(
            [
                B(
                    text="Подключить VPN",
                    web_app=WebAppInfo(
                        url=env("MINI_APP_URL") + f"?page=connect&sid={s.id}"
                    ),
                    style="primary",
                )
            ]
        )
    if s.link and active:
        link, branded = profile_links(s.id, s.link)
        rows.extend(link_buttons(s.id, link))
        if branded:
            rows.append([B(text="Страница подключения · QR", url=branded)])
    if active and not s.transition:
        rows.append([B(text="Устройства", callback_data=f"devices:{s.id}")])
    if t.trial:
        rows.append([B(text="Выбрать тариф", callback_data="buy")])
    elif not s.transition:
        if renewable(s.status, s.end, t, s.transition):
            rows.append(
                [B(text="Продлить подписку", callback_data=f"plan:{s.tid}:{s.id}")]
            )
        if allow_traffic and (s.traffic_cap or t.traffic) and active:
            rows.append(
                [B(text="Докупить ГБ · Белые списки", callback_data=f"packs:{s.id}")]
            )
    rows.append([B(text="К подпискам", callback_data="subscriptions")])
    return (
        f"{title}\n\n{lead}\n\n• Тариф · {t.name}\n• Устройств · {s.devices}\n• Белые списки · {traffic(s.traffic_cap or t.traffic)}\n• Срок · {until}",
        rows,
    )
