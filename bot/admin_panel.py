"""Owner-only administration inside the Telegram bot.

Read screens reuse the same database tables as the web panel. Financial and
discount actions require a fresh TOTP code and are written to the audit log.
"""

import json
from html import escape

from aiogram.types import InlineKeyboardButton as B
from aiogram.types import InlineKeyboardMarkup as K
from fastapi import HTTPException
from sqlalchemy import String, or_, select

from backend.admin import Action, apply_action
from backend.analytics import report as analytics_report
from backend.core import cache, count, env, now, one, require, setting
from backend.metrics import overview
from backend.offers import active as active_offer
from backend.schema import admins, audit, roles, subs, topups, users
from backend.security import admin_step_up
from backend.wallet import balance, display
from bot import icons

STATE = "adm:state:"
STATE_TTL = 300
METHODS = {
    "sbp_link": "СБП, вручную",
    "sbp": "СБП",
    "crypto": "Крипта, вручную",
    "stars": "Telegram Stars",
    "xrocket": "xRocket",
    "usdt": "Crypto Pay · USDT",
    "ton": "Crypto Pay · TON",
    "lave": "Lave Pay",
    "wallet": "Баланс",
}


def btn(text, data):
    return B(text=text, callback_data=data)


def rows_of(rows):
    return K(inline_keyboard=rows)


def money(kopecks):
    return display(int(kopecks or 0), None)


def signed_change(current, previous):
    if not previous:
        return "нет данных за прошлый период"
    change = (int(current) - int(previous)) * 100 / int(previous)
    sign = "+" if change > 0 else ""
    return f"{sign}{change:.1f}% к прошлому периоду"


async def is_owner(d, user):
    allowed = {x.strip() for x in env("ADMIN_IDS", "").replace(" ", "").split(",") if x.strip()}
    if str(user.tg) not in allowed:
        return False
    role = await d.scalar(
        select(roles.c.role)
        .select_from(admins)
        .join(roles, roles.c.id == admins.c.role_id)
        .join(users, users.c.id == admins.c.uid)
        .where(
            admins.c.uid == user.id,
            admins.c.enabled,
            roles.c.role == "owner",
            ~users.c.blocked,
        )
    )
    return role == "owner"


async def send(m, text, rows):
    async def deliver(buttons, custom):
        await m.answer(escape(text)[:4000], reply_markup=rows_of(buttons), protect_content=True)
    await icons.with_icons(rows, deliver)


async def home(d):
    stamp = now()
    total_users = await count(d, users)
    new_users = await count(d, users, users.c.created >= stamp - 86400)
    active = await count(d, subs, subs.c.status == "active", subs.c.end > stamp)
    expired = await count(d, subs, subs.c.status == "expired")
    pending = await count(d, topups, topups.c.status == "pending")
    workers = bool(await cache.get("worker"))
    scheduler = bool(await cache.get("scheduler"))
    offers = (await setting(d, "offer_settings")).get("enabled", True)
    text = (
        "SbaVPN · Админка\n\n"
        f"Пользователи: {total_users} · новых за 24 ч: {new_users}\n"
        f"Активные подписки: {active} · истёкшие: {expired}\n"
        f"Заявки на пополнение: {pending}\n"
        f"Обработчик: {'на связи' if workers else 'нет сигнала'} · "
        f"планировщик: {'на связи' if scheduler else 'нет сигнала'}\n"
        f"Автоматические предложения: {'включены' if offers else 'выключены'}"
    )
    metrics = await overview(d)
    text += (
        f"\n\nСегодня · МСК\nПробных активаций · {metrics['activated']}  ·  Оплат · {metrics['purchases']}"
        f"\nАктивных без пробных · {metrics['regular']}  ·  Пробных · {metrics['trials']}"
    )
    url = env("ADMIN_URL") or f"https://{env('DOMAIN')}/admin/"
    rows = [
        [btn("По периодам","report:open"),B(text="Пост в канал",url=url+"?section=channel")],
        [btn("Сводка", "adm:home"), btn("Аналитика", "adm:stats:30")],
        [btn(f"Заявки СБП · {pending}", "adm:topups:0"), btn("Пользователи", "adm:users:0")],
        [btn("Найти пользователя", "adm:search"), btn("Автопредложения", "adm:offer_toggle")],
        [btn("Обновить", "adm:home")],
    ]
    return text, rows


async def stats(d, days):
    data = await analytics_report(d, days)
    total = data["total"]
    previous = data.get("previous_total") or {}
    rub = (total.get("revenue") or {}).get("RUB") or {}
    topups_total = sum(
        int(item.get("amount_kopecks") or 0)
        for item in (total.get("topups") or {}).values()
    )
    topup_count = sum(
        int(item.get("count") or 0) for item in (total.get("topups") or {}).values()
    )
    conversion = (
        f"{total['converted']} из {total['trials']} · "
        f"{100 * total['converted'] / total['trials']:.1f}%"
        if total.get("trials")
        else "—"
    )
    lines = [
        f"SbaVPN · Аналитика за {days} дн.",
        f"Период: {data['from_date']} — {data['to_date']} (UTC)",
        "",
        f"Новые аккаунты: {total['registrations']} ({signed_change(total['registrations'], previous.get('registrations'))})",
        f"Уникальные со входом: {total['visitors']} ({signed_change(total['visitors'], previous.get('visitors'))})",
        f"Пробники: {total['trials']} ({signed_change(total['trials'], previous.get('trials'))})",
        f"Конверсия после пробника: {conversion}",
        f"Покупки: {total['purchases']} · продления: {total['renewals']}",
        f"Пополнения: {topup_count} · {money(topups_total)}",
        f"Выручка RUB: {money(rub.get('gross_minor'))} · продаж: {rub.get('sales', 0)}",
        f"Рефералы: {total['referrals']} · комиссии: {money(total['referral_commission'])}",
    ]
    rows = [
        [btn("7 дн.", "adm:stats:7"), btn("30 дн.", "adm:stats:30"), btn("90 дн.", "adm:stats:90")],
        [btn("Обновить", f"adm:stats:{days}"), btn("Назад", "adm:home")],
    ]
    return "\n".join(lines), rows


async def users_page(d, page):
    page = max(0, min(page, 100000))
    size = 5
    total = await count(d, users)
    items = (
        await d.execute(
            select(users.c.id, users.c.name, users.c.username, users.c.tg, users.c.blocked)
            .order_by(users.c.id.desc())
            .limit(size)
            .offset(page * size)
        )
    ).mappings().all()
    lines = [f"SbaVPN · Пользователи · всего {total}", f"Страница {page + 1}"]
    rows = []
    for item in items:
        name = item["name"] or "Без имени"
        username = "@" + item["username"] if item["username"] else "без @"
        status = " · заблокирован" if item["blocked"] else ""
        lines.append(f"#{item['id']} · {name} · {username} · ID {item['tg']}{status}")
        rows.append([btn(f"#{item['id']} {name[:28]}", f"adm:user:{item['id']}")])
    if not items:
        lines.append("Пользователи не найдены.")
    nav = []
    if page > 0:
        nav.append(btn("Назад", f"adm:users:{page - 1}"))
    if (page + 1) * size < total:
        nav.append(btn("Далее", f"adm:users:{page + 1}"))
    if nav:
        rows.append(nav)
    rows.append([btn("Найти по имени или ID", "adm:search"), btn("В админку", "adm:home")])
    return "\n".join(lines), rows


async def search_start():
    text = (
        "SbaVPN · Поиск пользователя\n\n"
        "Отправьте имя, @username или Telegram ID одним сообщением. "
        "Поиск действует 5 минут."
    )
    return text, [[btn("Отмена", "adm:cancel")]]


async def search_results(d, query):
    q = query.strip().lstrip("@")[:80]
    condition = or_(
        users.c.name.ilike("%" + q + "%"),
        users.c.username.ilike("%" + q + "%"),
        users.c.tg.cast(String).ilike("%" + q + "%"),
    )
    items = (
        await d.execute(
            select(users.c.id, users.c.name, users.c.username, users.c.tg, users.c.blocked)
            .where(condition)
            .order_by(users.c.id.desc())
            .limit(8)
        )
    ).mappings().all()
    lines = [f"SbaVPN · Поиск: {q}"]
    rows = []
    for item in items:
        name = item["name"] or "Без имени"
        username = "@" + item["username"] if item["username"] else "без @"
        lines.append(f"#{item['id']} · {name} · {username} · ID {item['tg']}")
        rows.append([btn(f"#{item['id']} {name[:28]}", f"adm:user:{item['id']}")])
    if not items:
        lines.append("Ничего не найдено. Попробуйте другой запрос.")
    rows.append([btn("Искать снова", "adm:search"), btn("В админку", "adm:home")])
    return "\n".join(lines), rows


async def user_card(d, uid):
    user = await one(d, users, users.c.id == uid)
    require(user, "Пользователь не найден", 404)
    active = await count(d, subs, subs.c.uid == uid, subs.c.status == "active", subs.c.end > now())
    offer = await active_offer(d, uid)
    text = (
        f"SbaVPN · Пользователь #{user.id}\n\n"
        f"{user.name or 'Без имени'}"
        + (f" · @{user.username}" if user.username else "")
        + f"\nTelegram ID: {user.tg}\n"
        f"Баланс: {money(await balance(d, uid))}\n"
        f"Активных подписок: {active}\n"
        f"Статус: {'заблокирован' if user.blocked else 'активен'}\n"
        f"Персональная скидка: {str(offer['percent']) + '% до ' + str(offer['expires']) if offer else 'нет'}"
    )
    rows = [
        [btn("Скидка 10%", f"adm:offer:{uid}:10"), btn("Скидка 15%", f"adm:offer:{uid}:15")],
        [btn("Случайно 10/15%", f"adm:offer:{uid}:random")],
        [btn("Назад к пользователям", "adm:users:0"), btn("В админку", "adm:home")],
    ]
    return text, rows


async def topups_page(d, page):
    page = max(0, min(page, 100000))
    size = 5
    total = await count(d, topups, topups.c.status == "pending")
    items = (
        await d.execute(
            select(topups)
            .where(topups.c.status == "pending")
            .order_by(topups.c.id.desc())
            .limit(size)
            .offset(page * size)
        )
    ).mappings().all()
    lines = [f"SbaVPN · Заявки на пополнение · ожидают {total}", f"Страница {page + 1}"]
    rows = []
    for item in items:
        method = METHODS.get(item["method"], item["method"])
        lines.append(
            f"№{item['id']} · {method} · {money(item['amount'])} · пользователь #{item['uid']}"
        )
        rows.append([btn(f"№{item['id']} · {money(item['amount'])}", f"adm:topup:{item['id']}")])
    if not items:
        lines.append("Ожидающих заявок нет.")
    nav = []
    if page > 0:
        nav.append(btn("Назад", f"adm:topups:{page - 1}"))
    if (page + 1) * size < total:
        nav.append(btn("Далее", f"adm:topups:{page + 1}"))
    if nav:
        rows.append(nav)
    rows.append([btn("Обновить", f"adm:topups:{page}"), btn("В админку", "adm:home")])
    return "\n".join(lines), rows


async def topup_card(d, tid):
    item = await one(d, topups, topups.c.id == tid)
    require(item, "Заявка не найдена", 404)
    method = METHODS.get(item.method, item.method)
    invoice = "выдан" if item.invoice else "не выдан"
    text = (
        f"SbaVPN · Заявка №{item.id}\n\n"
        f"Пользователь: #{item.uid}\n"
        f"Способ: {method}\n"
        f"Сумма: {money(item.amount)}\n"
        f"Статус: {item.status}\n"
        f"Счёт: {invoice}"
    )
    rows = []
    if item.status == "pending":
        if item.method in ("sbp_link", "crypto") and not item.invoice:
            text += "\n\nСначала выдайте ссылку на счёт в веб-админке."
            rows.append([btn("Отклонить", f"adm:reject:{item.id}")])
        else:
            rows.append(
                [
                    btn("Подтвердить", f"adm:approve:{item.id}"),
                    btn("Отклонить", f"adm:reject:{item.id}"),
                ]
            )
    rows.append([btn("К списку заявок", "adm:topups:0"), btn("В админку", "adm:home")])
    return text, rows


async def set_state(uid, payload):
    await cache.set(STATE + str(uid), json.dumps(payload), ex=STATE_TTL)


async def ask_otp(m, user, pending, title):
    await set_state(user.id, {"kind": "otp", "pending": pending})
    text = (
        f"SbaVPN · {title}\n\n"
        "Введите новый шестизначный код из приложения 2FA одним сообщением. "
        "Код действует 30 секунд. Операция не выполнится без верного кода."
    )
    await send(m, text, [[btn("Отмена", "adm:cancel")]])


async def finish_action(m, d, user, pending, code):
    require(
        isinstance(code, str) and code.strip().isdigit() and len(code.strip()) == 6,
        "Введите шестизначный код из приложения 2FA",
    )
    await admin_step_up(user.id, code.strip(), pending["op"])
    result = await apply_action(
        pending["op"], Action(id=int(pending["id"]), data=pending.get("data") or {}), d, user
    )
    text = {
        "personal_offer": "Персональная скидка выдана и отправлена пользователю.",
        "offer_settings": "Настройка автоматических предложений сохранена.",
        "approve_sbp": f"Заявка №{pending['id']} подтверждена. Баланс пополнен.",
        "reject_sbp": f"Заявка №{pending['id']} отклонена.",
    }.get(pending["op"], "Операция выполнена.")
    if pending["op"] == "personal_offer" and result:
        text += f" Размер: {result.get('percent')}%."
    await send(m, "SbaVPN · Готово\n\n" + text, [[btn("В админку", "adm:home")]])


async def handle_input(m, d, user, state):
    kind = state.get("kind")
    text = (m.text or "").strip()
    if kind == "search":
        result = await search_results(d, text)
        await send(m, *result)
        return
    if kind == "bank_ref":
        if not 4 <= len(text) <= 100:
            await set_state(user.id, state)
            await send(
                m,
                "SbaVPN · Нужен номер операции\n\nВведите номер операции из банковской выписки (от 4 символов).",
                [[btn("Отмена", "adm:cancel")]],
            )
            return
        pending = {
            "op": "approve_sbp",
            "id": state["id"],
            "data": {"bank_ref": text, "comment": ""},
        }
        await ask_otp(m, user, pending, f"Подтверждение заявки №{state['id']}")
        return
    if kind == "otp":
        pending = state["pending"]
        try:
            await finish_action(m, d, user, pending, text)
        except HTTPException as exc:
            await set_state(user.id, state)
            detail = exc.detail if isinstance(exc.detail, str) else "Не удалось выполнить операцию"
            await send(m, "SbaVPN · Код не принят\n\n" + detail, [[btn("Отмена", "adm:cancel")]])
        return


async def render(m, user, key, d):
    if not await is_owner(d, user):
        await send(m, "Раздел доступен только владельцу SbaVPN.", [[btn("Главное меню", "menu")]])
        return
    parts = key.split(":")
    action = parts[1] if len(parts) > 1 else "home"
    args = parts[2:]
    if action == "cancel":
        await cache.delete(STATE + str(user.id))
        text, rows = await home(d)
        await send(m, text, rows)
        return
    if action == "home":
        text, rows = await home(d)
        await send(m, text, rows)
        return
    if action == "stats":
        days = int(args[0]) if args and args[0].isdigit() else 30
        require(days in (1, 7, 30, 90, 365), "Выберите период из кнопок")
        try:
            text, rows = await stats(d, days)
        except HTTPException:
            raise
        await send(m, text, rows)
        return
    if action == "users":
        page = int(args[0]) if args and args[0].isdigit() else 0
        text, rows = await users_page(d, page)
        await send(m, text, rows)
        return
    if action == "search":
        await set_state(user.id, {"kind": "search"})
        text, rows = await search_start()
        await send(m, text, rows)
        return
    if action == "user":
        uid = int(args[0])
        text, rows = await user_card(d, uid)
        await send(m, text, rows)
        return
    if action == "topups":
        page = int(args[0]) if args and args[0].isdigit() else 0
        text, rows = await topups_page(d, page)
        await send(m, text, rows)
        return
    if action == "topup":
        text, rows = await topup_card(d, int(args[0]))
        await send(m, text, rows)
        return
    if action == "offer":
        uid = int(args[0])
        value = args[1] if len(args) > 1 else "random"
        require(value in ("10", "15", "random"), "Некорректная скидка")
        data = {} if value == "random" else {"percent": int(value)}
        title = f"Скидка {value + '%' if value != 'random' else '10 или 15%'} пользователю #{uid} на 24 часа"
        await ask_otp(m, user, {"op": "personal_offer", "id": uid, "data": data}, title)
        return
    if action == "offer_toggle":
        current = (await setting(d, "offer_settings")).get("enabled", True)
        await ask_otp(
            m,
            user,
            {"op": "offer_settings", "id": 0, "data": {"enabled": not current}},
            "Автоматические предложения · " + ("выключить" if current else "включить"),
        )
        return
    if action == "approve":
        tid = int(args[0])
        item = await one(d, topups, topups.c.id == tid)
        require(item and item.status == "pending", "Заявка уже обработана или отсутствует", 409)
        await set_state(user.id, {"kind": "bank_ref", "id": tid})
        await send(
            m,
            f"SbaVPN · Подтверждение заявки №{tid}\n\n"
            f"Сумма: {money(item.amount)} · {METHODS.get(item.method, item.method)}\n"
            "Введите номер операции из банковской выписки одним сообщением.",
            [[btn("Отмена", "adm:cancel")]],
        )
        return
    if action == "reject":
        tid = int(args[0])
        item = await one(d, topups, topups.c.id == tid)
        require(item and item.status == "pending", "Заявка уже обработана или отсутствует", 409)
        await ask_otp(
            m,
            user,
            {"op": "reject_sbp", "id": tid, "data": {"bank_ref": "", "comment": ""}},
            f"Отклонение заявки №{tid}",
        )
        return
    if action == "audit":
        items = (
            await d.execute(select(audit).order_by(audit.c.id.desc()).limit(10))
        ).mappings().all()
        lines = ["SbaVPN · Последние действия администраторов"]
        for item in items:
            lines.append(f"{item['created']} · {item['action']} · {item['target'] or ''}")
        await send(m, "\n".join(lines), [[btn("В админку", "adm:home")]])
        return
    text, rows = await home(d)
    await send(m, text, rows)
