import asyncio
import json
import re
import sys
from datetime import datetime, timedelta, timezone

from aiogram import Bot
from aiogram.exceptions import (
    TelegramBadRequest,
    TelegramForbiddenError,
    TelegramRetryAfter,
)
from aiogram.types import FSInputFile, InlineKeyboardButton, InlineKeyboardMarkup
from fastapi import HTTPException
from sqlalchemy import delete, func, select

from backend.access import access_open, deadline, renewable
from backend.assets import manifest, root
from backend.backup import KIND, export_loop
from backend.core import (
    add,
    cache,
    db,
    edit,
    enqueue,
    env,
    notify,
    now,
    one,
    require,
)
from backend.integrations.hexpartners import ProviderError, api_key, hexapi, sandbox
from backend.integrations.payments import adapters
from backend.operations import daily, low_balance, owners, quota, quota_warning
from backend.sales import (
    cancel,
    credit,
    fulfill,
    owned,
    reconcile,
    reward,
    stars,
    subvalues,
    trial_consumed,
)
from backend.schema import (
    casts,
    deliveries,
    events,
    jobs,
    logs,
    notes,
    orders,
    rewards,
    sessions,
    subs,
    tariffs,
    users,
    visits,
)
from backend.wallet import display, refresh_rate
from bot import icons, presentation
from bot.storefront import activation


async def deliver(d, bot, j):
    card = None
    ads = j.kind == "ad"
    obj = await one(
        d, deliveries if ads else notes, (deliveries if ads else notes).c.id == j.target
    )
    u = await one(d, users, users.c.id == obj.uid)
    if ads:
        b = await one(d, casts, casts.c.id == obj.bid)
        if b.cancelled or not u.marketing or u.blocked:
            await edit(d, deliveries, obj.id, status="skipped")
            return
        kb = (
            InlineKeyboardMarkup(
                inline_keyboard=[[InlineKeyboardButton(text=b.button, url=b.url)]]
            )
            if b.button
            else None
        )
    else:
        category = obj.key.partition(":")[0]
        if (
            obj.sent
            or category == "credit"
            or u.blocked
            or not {
                "expire": u.alerts,
                "trial-reminder": u.alerts and u.marketing,
                "trial-onboarding": u.marketing,
                "personal-offer": u.marketing,
                "quota": u.traffic_alerts,
                "access": u.access_alerts,
            }.get(category, True)
        ):
            return
        message = obj.body
        kb = None
        parse_mode = None
        kind, _, ref = obj.key.partition(":")
        if kind == "trial-onboarding":
            parts = ref.split(":")
            require(len(parts) == 3, "Некорректное напоминание")
            uid, created, hours = int(parts[0]), int(parts[1]), int(parts[2])
            if (
                uid != u.id
                or u.created != created
                or hours not in TRIAL_ONBOARDING_HOURS
                or await trial_consumed(d, u.id)
                or not u.marketing
            ):
                return
            icons.ids = json.loads(await cache.get(f"icons:{bot.id}") or "{}")
            message = trial_onboarding_text(hours)
            parse_mode = "HTML"
            kb = InlineKeyboardMarkup(
                inline_keyboard=[
                    [
                        InlineKeyboardButton(
                            text="Активировать пробник",
                            callback_data="trial",
                            style="primary",
                        )
                    ]
                ]
            )
        if kind == "personal-offer":
            from backend.offers import active

            offer = await active(d, u.id)
            offer_id, _, reason = ref.partition(":")
            if not offer or str(offer.id) != offer_id:
                return
            if reason.startswith("offer-inactive:"):
                last = await d.scalar(select(func.max(visits.c.created)).where(
                    visits.c.uid == u.id, visits.c.channel == "bot"))
                if last and last > int(reason.rsplit(":", 1)[1]):
                    return
            if reason.startswith("offer-trial:"):
                purchased = await d.scalar(select(orders.c.id).join(
                    tariffs, orders.c.tid == tariffs.c.id).where(
                    orders.c.uid == u.id, ~tariffs.c.trial,
                    orders.c.status.in_(("paid", "issued"))).limit(1))
                if purchased:
                    return
            message = (
                f"Для вас персональная скидка {offer.percent}% на подписку SbaVPN.\n\n"
                f"Предложение действует до {deadline(offer.expires)}. "
                "Выберите тариф — специальная цена будет показана перед оплатой."
            )
        actions = {
            "personal-offer": ("Выбрать подписку со скидкой", "buy"),
            "fund": ("Мой баланс", "balance"),
            "skip": ("Мои подписки", "subscriptions"),
            "renewed": ("Мои подписки", "subscriptions"),
            "welcome": ("Мой баланс", "balance"),
            "sbp-result": ("Мой баланс", "balance"),
            "manual-ready": ("Открыть заявку", "sbpinfo:" + ref),
            "pay": ("Открыть заказ", "order:" + ref),
            "delay": ("Помощь с оплатой", "paysupport"),
            "credit": ("Мой профиль", "profile"),
            "reply": ("Поддержка", "support"),
            "referral-rub": ("Мои приглашения", "referral"),
            "deposit-reward": ("Мои приглашения", "referral"),
        }
        if kind == "quota":
            sid = int(ref.split(":")[0])
            s = await one(d, subs, subs.c.id == sid, subs.c.uid == u.id)
            warning = quota_warning(s)
            if not warning or warning[0] != obj.key:
                return
            message = warning[1]
            actions[kind] = ("Моя подписка", f"sub:{sid}")
        if kind == "access":
            sid, end, reason, _ = ref.split(":")
            s = await one(d, subs, subs.c.id == int(sid), subs.c.uid == u.id)
            stamp = now()
            if not s or s.end != int(end) or stamp - obj.created > 900:
                return
            if reason in ("limit", "full", "refused", "hwid"):
                from backend.access import notice_key

                if (
                    not access_open(s.status, s.end, stamp)
                    or s.transition
                    or await cache.get(notice_key(s.id, s.end)) != reason
                ):
                    return
            elif access_open(s.status, s.end, stamp):
                return
            message = f"Подписка №{s.id}\n\n{message}"
            actions[kind] = (
                ("Устройства", f"devices:{sid}")
                if reason in ("limit", "full")
                else ("Диагностика", f"diagnose:{sid}")
            )
        if kind == "refund":
            actions[kind] = ("Мой баланс", "balance")
        if kind == "traffic":
            actions[kind] = ("Моя подписка", "sub:" + ref.split(":")[-1])
        if kind == "trial-reminder":
            sid, end, hours = map(int, ref.split(":"))
            s = await one(d, subs, subs.c.id == sid, subs.c.uid == u.id)
            stamp = now()
            if (
                not s
                or s.status != "active"
                or hours not in (48, 24, 10, 5)
                or s.end != end
                or not 0 <= stamp - (end - hours * 3600) < 120
            ):
                return
            t = await one(d, tariffs, tariffs.c.id == s.tid)
            if not t or not t.trial:
                return
            purchased = await d.scalar(
                select(orders.c.id)
                .join(tariffs, orders.c.tid == tariffs.c.id)
                .where(
                    orders.c.uid == u.id,
                    orders.c.created >= s.created,
                    orders.c.status.in_(("paid", "issued")),
                    ~tariffs.c.trial,
                )
                .limit(1)
            )
            if purchased:
                return
            actions[kind] = ("Выбрать подписку", "buy")
        if kind in actions:
            label, target = actions[kind]
            kb = InlineKeyboardMarkup(
                inline_keyboard=[
                    [InlineKeyboardButton(text=label, callback_data=target)]
                ]
            )
            if kind in ("fund", "delay"):
                message = message.replace(
                    " Откройте /balance для проверки.", ""
                ).removesuffix(" /paysupport")
        if obj.key.startswith(("manual-ready:", "update-invoice:")):
            manual = obj.key.startswith("manual-ready:")
            key = ("sbpinfo:" if manual else "order:") + obj.key.split(":", 1)[1]
            async with cache.lock(
                f"screen-lock:{u.tg}", timeout=45, blocking_timeout=40
            ):
                mid, _, current = (await cache.get(f"screen:{u.id}") or "").partition(
                    "|"
                )
                if current == key and mid.isdigit():
                    from bot.main import page
                    from bot.rubles import enabled

                    if not await enabled(d):
                        return
                    icons.ids = json.loads(await cache.get(f"icons:{bot.id}") or "{}")
                    section, caption, buttons = await page(d, u, key)
                    caption, buttons, _ = await presentation.customized(
                        d, section, caption, buttons
                    )

                    async def update(rows, custom):
                        import re

                        await bot.edit_message_caption(
                            chat_id=u.tg,
                            message_id=int(mid),
                            caption=caption
                            if custom
                            else re.sub(r"</?tg-emoji[^>]*>", "", caption),
                            parse_mode="HTML",
                            reply_markup=InlineKeyboardMarkup(inline_keyboard=rows),
                        )

                    try:
                        await icons.with_icons(buttons, update, caption=caption)
                    except TelegramBadRequest as exc:
                        if "not modified" not in exc.message.lower():
                            raise
                    await edit(d, notes, obj.id, sent=True)
                    return
            if not manual:
                return
        if obj.key.startswith("invoice:"):
            bill = await one(
                d,
                orders,
                orders.c.uid == u.id,
                orders.c.ref == obj.key[8:],
            )
            if (
                not bill
                or bill.method != "stars"
                or bill.status != "pending"
                or bill.expires <= now()
                or not bill.url
            ):
                return
            kb = InlineKeyboardMarkup(
                inline_keyboard=[
                    [
                        InlineKeyboardButton(
                            text=f"Оплатить {bill.amount} ⭐"
                            if bill.method == "stars"
                            else "Оплатить счёт",
                            url=bill.url,
                            style="primary",
                        )
                    ],
                    [
                        InlineKeyboardButton(
                            text="Проверить заказ", callback_data="order:" + bill.ref
                        )
                    ],
                ]
            )
        if obj.key.startswith("expire:"):
            _, sid, end, window = obj.key.split(":")
            s = await one(d, subs, subs.c.id == int(sid), subs.c.uid == u.id)
            stamp = now()
            # A stopped worker may have accumulated several reminders for one term.
            if (
                not s
                or s.end != int(end)
                or s.status not in ("active", "expired")
                or (s.status == "expired" and s.end > stamp)
                or max(0, (s.end - stamp + 86399) // 86400) != int(window)
            ):
                return

            t = await one(d, tariffs, tariffs.c.id == s.tid)
            if not t.days or s.end <= 0:
                return
            if t.trial and s.end > stamp:
                return  # Trial reminders use the explicit hourly schedule below.
            from backend.sales import methods

            rubles = await methods(d, "rub_chat")
            method = "wallet" if rubles else "stars"
            can_renew = (
                renewable(s.status, s.end, t, s.transition)
                and t.prices.get(method)
                and (rubles or "stars" in await methods(d, "mini"))
            )
            message = reminder_text(
                s.end,
                now(),
                "Пробный период" if t.trial else f"Подписка «{t.name}»",
                can_renew=bool(can_renew),
            )
            from backend.automatic import price, trial_offer

            offer = await trial_offer(d, u, s) if t.trial and s.end <= now() else None
            if offer:
                message = f"{u.name[:35]}, пробный период завершён.\n\nДля вас подобрали «{offer.name}» на {offer.days} дн. · до {offer.devices} устр. · {display(price(offer), None)}.\nСписание только после вашего подтверждения."
                label, target = "Посмотреть тариф", f"plan:{offer.id}"
            elif s.renew_terms and s.end > stamp:
                message = f"До {deadline(s.end)} действует «{t.name}». Включено автопродление с баланса до {display(s.renew_terms['limit'], None)}. Проверьте остаток средств."
                label, target = "Управлять подпиской", f"sub:{s.id}"
            elif s.transition and s.end > stamp:
                label, target = "Завершить подключение", f"sub:{s.id}"
            elif can_renew:
                label, target = "Продлить подписку", f"plan:{s.tid}:{s.id}"
            else:
                label, target = "Выбрать тариф", "buy"
            kb = InlineKeyboardMarkup(
                inline_keyboard=[
                    [
                        InlineKeyboardButton(
                            text=label, callback_data=target, style="primary"
                        )
                    ]
                ]
            )
        if obj.key.startswith("issue:"):
            o = await one(d, orders, orders.c.ref == obj.key[6:])
            s = await owned(d, u.id, o.issued)
            t = await one(d, tariffs, tariffs.c.id == s.tid)
            if s.status == "active" and s.end > now():
                from backend.sales import methods

                caption, rows = activation(
                    s, t, o.renew, allow_traffic=bool(await methods(d, "rub_chat"))
                )
                card = root / (await manifest(d))["active"]
                kb = InlineKeyboardMarkup(inline_keyboard=rows)
            else:
                return
    await asyncio.sleep(0.065)
    if not await cache.set(f"send:{u.id}", 1, nx=True, ex=1):
        raise ProviderError("telegram_limit", 2)
    state = "sent"

    async def send(rows, custom):
        markup = InlineKeyboardMarkup(inline_keyboard=rows) if rows else None
        send_kwargs = {"parse_mode": parse_mode} if parse_mode else {}
        if card:
            key = f"photo:{bot.id}:{card.name}:{card.stat().st_mtime_ns}"
            cached = await cache.get(key)
            try:
                sent = await bot.send_photo(
                    u.tg,
                    cached or FSInputFile(card),
                    caption=caption,
                    reply_markup=markup,
                )
            except TelegramBadRequest as exc:
                if not cached or "file" not in exc.message.lower():
                    raise
                sent = await bot.send_photo(
                    u.tg, FSInputFile(card), caption=caption, reply_markup=markup
                )
            if sent.photo:
                await cache.set(key, sent.photo[-1].file_id)
        elif ads and b.image:
            await bot.send_photo(
                u.tg, FSInputFile(root / b.image), caption=b.body, reply_markup=markup
            )
        else:
            text = b.body if ads else message
            if parse_mode and not custom:
                text = re.sub(r"</?tg-emoji[^>]*>", "", text)
            await bot.send_message(
                u.tg, text, reply_markup=markup, **send_kwargs
            )

    try:
        if kb:
            icons.ids = json.loads(await cache.get(f"icons:{bot.id}") or "{}")
            await icons.with_icons(kb.inline_keyboard, send)
        else:
            await send([], False)
    except TelegramRetryAfter as e:
        raise ProviderError("telegram_limit", e.retry_after + 1)
    except (TelegramForbiddenError, TelegramBadRequest):
        state = "failed"
        await add(d, logs, action="delivery", error="telegram_rejected")
    if ads:
        await edit(d, deliveries, obj.id, status=state)
    else:
        await edit(d, notes, obj.id, sent=state == "sent")


async def work(d, j, bot):
    k, i = j.kind, j.target
    if k == "check_access":
        from backend.diagnostics import check_access

        return await check_access(d, j)
    if k in ("finish_purchase", "auto_renew"):
        from backend.automatic import execute

        return await execute(d, j)
    if k in ("notify", "ad"):
        return await deliver(d, bot, j)
    if k == "traffic":
        from backend.traffic import issue

        return await issue(d, i)
    if k == "release":
        r = await one(d, rewards, rewards.c.id == i, lock=True)
        if not r.paid and r.release <= now():
            if r.amount:
                await credit(d, r.uid, r.amount, "referral")
            if r.rub_kopecks:
                await notify(
                    d,
                    r.uid,
                    f"referral-rub:{r.id}",
                    "Зачислено за приглашение: " + display(r.rub_kopecks, None),
                )
            await edit(d, rewards, i, paid=True)
        return
    if k == "star_sync":
        # Recover an update lost after Telegram acknowledged it, without trusting the client.
        transactions = (
            await bot.get_star_transactions(offset=i, limit=100)
        ).transactions
        for tx in transactions:
            src = tx.source
            if (
                getattr(src, "transaction_type", None) != "invoice_payment"
                or not src.invoice_payload
            ):
                continue
            if await one(
                d,
                orders,
                orders.c.ref == src.invoice_payload,
                orders.c.status.in_(["pending", "expired"]),
                orders.c.method == "stars",
            ):
                try:
                    await stars(
                        d, src.user.id, src.invoice_payload, tx.amount, "XTR", tx.id
                    )
                except HTTPException:
                    await add(d, logs, action=k, error="star_mismatch")
        if len(transactions) == 100:
            await enqueue(
                d,
                "star_sync",
                i + 100,
                j.key.split(":page:")[0] + f":page:{i + 100}",
                due=now() + 1,
            )
        return
    if k == "balance":
        v = await hexapi.balance()
        await cache.set("balance", v["spendable_usd"], ex=600)
        await low_balance(d, v["spendable_minor"])
        return
    if k == "sync":
        s = await one(d, subs, subs.c.id == i, lock=True)
        v = await hexapi.info(s.remote)
        values = subvalues(v)
        await edit(d, subs, i, **values)
        await quota(d, await one(d, subs, subs.c.id == i))
        if (
            j.key.startswith("hex:")
            and values["status"] in ("active", "expired")
            and await d.scalar(select(tariffs.c.days).where(tariffs.c.id == s.tid))
        ):
            await remind(
                d,
                s.id,
                s.uid,
                values["end"],
                s.created,
                now(),
                confirmed_expired=values["status"] == "expired",
            )
        return
    o = await one(d, orders, orders.c.id == i, lock=True)
    if k == "invoice":
        if o.status != "pending" or o.url:
            return
        if o.expires < now():
            return await cancel(d, o, "expired")
        pid, url = await adapters[o.method].create(o)
        require(url.startswith("https://"))
        await edit(d, orders, i, provider_id=pid, url=url)
        if o.method == "stars" and not o.snapshot.get("chat"):
            await notify(
                d,
                o.uid,
                "invoice:" + o.ref,
                f"Счёт №{o.id} · {o.snapshot['name']}\nК оплате {o.amount} ⭐. Подтвердите платёж в Telegram.",
            )
        elif o.tid is None and o.snapshot.get("chat"):
            await notify(
                d, o.uid, "update-invoice:" + o.ref, "Обновить карточку пополнения"
            )
    elif k == "check":
        if o.status != "pending":
            return
        await reconcile(d, o)
        if (
            o.expires < now()
            and (await one(d, orders, orders.c.id == i)).status == "pending"
        ):
            if o.method == "stars" or not o.provider_id:
                await cancel(d, o, "expired")
            elif o.url:
                # Provider may still settle a pending redirect. Keep the reservation until terminal state.
                await edit(d, orders, i, url="")
    elif k == "issue":
        await fulfill(d, o)
    elif k == "extra":
        s = await owned(d, o.uid, o.issued, True)
        require(not s.transition)
        if o.snapshot.get("vpn_request", {}).get("sandbox", sandbox()) != sandbox():
            raise ProviderError("environment_mismatch", 600)
        if sandbox() and now() - o.created >= 604800:
            raise ProviderError("sandbox_history_expired", 3600)
        days = o.snapshot["extra"]
        if "extra_cap" not in o.snapshot:
            cap = await hexapi.quote(s.remote, days)
            await edit(d, orders, i, snapshot={**o.snapshot, "extra_cap": cap})
            await enqueue(d, "extra", i, "extra-quoted:" + o.ref)
            return
        cap = o.snapshot["extra_cap"]
        v = await hexapi.extra(s.remote, o.ref + "-extra", days, cap)
        require(v["subscription_id"] == s.remote)
        await edit(d, subs, s.id, **subvalues(v))
        await edit(d, orders, i, cost=o.cost + cap)
        await add(d, events, oid=i, event="extra", detail=str(cap))
    elif k == "reward":
        await reward(d, o)
    else:
        raise ValueError()


async def tick(bot):
    async with db.begin() as d:
        q = (
            select(jobs)
            .where(~jobs.c.done, jobs.c.due <= now(), jobs.c.kind != KIND)
            .order_by(jobs.c.due, jobs.c.id)
            .limit(1)
            .with_for_update(skip_locked=True)
        )
        j = (await d.execute(q)).mappings().first()
        if not j:
            return False
        try:
            async with d.begin_nested():
                await work(d, j, bot)
            await edit(d, jobs, j.id, done=True, error="")
        except Exception as e:
            code = e.code if isinstance(e, ProviderError) else type(e).__name__
            delay = max(getattr(e, "delay", 1), min(3600, 2 ** min(12, j.attempts + 1)))
            await edit(
                d, jobs, j.id, attempts=j.attempts + 1, error=code, due=now() + delay
            )
            await add(d, logs, action=j.kind, error=code)
            if j.kind in ("traffic", "issue") and j.attempts >= 2:
                await owners(
                    d,
                    f"problem:{j.kind}:{j.target}",
                    f"Задержка выдачи №{j.target} · {j.kind} · {code}. Проверьте очередь в админке.",
                )
            if j.kind == "traffic" and j.attempts >= 2:
                from backend.schema import traffic_sales

                sale = await one(d, traffic_sales, traffic_sales.c.id == j.target)
                await notify(
                    d,
                    sale.uid,
                    f"delay:traffic:{j.target}",
                    "Подключение пакета задерживается. Платить повторно не нужно.",
                )
            if (
                j.kind in ("issue", "extra")
                and isinstance(e, ProviderError)
                and (
                    j.attempts >= 2
                    or code
                    in (
                        "operation_unknown",
                        "external_user_conflict",
                        "insufficient_balance",
                        "max_charge_exceeded",
                        "trial_channel_required",
                    )
                )
            ):
                o = await one(d, orders, orders.c.id == j.target)
                if o:
                    await notify(
                        d,
                        o.uid,
                        f"delay:{j.kind}:{o.id}",
                        f"Заказ №{o.id}. {e.public} Повторно платить не нужно.",
                    )
        return True


TRIAL_ONBOARDING_HOURS = (2, 12, 24, 48, 72, 120, 168)
TRIAL_ONBOARDING_MESSAGES = {
    2: ("gift", "Пробный период ждёт", "Вы зарегистрировались в SbaVPN, но ещё не активировали бесплатный пробный доступ. Подключите VPN и проверьте скорость без оплаты."),
    12: ("bolt", "Подключение за пару минут", "Бесплатный пробный период всё ещё доступен. Выберите тариф, установите приложение и добавьте ссылку из раздела «Мои подписки»."),
    24: ("clock", "Не забудьте про пробник", "Прошёл день с регистрации, а пробный доступ ещё не активирован. Оцените SbaVPN на своих устройствах без оплаты."),
    48: ("crown", "SbaVPN готов к проверке", "Активируйте пробный период и посмотрите, как работает VPN на телефоне или компьютере. Это бесплатно до первого подключения."),
    72: ("signal", "Стабильное соединение рядом", "Пробный доступ всё ещё ждёт. Подключитесь к SbaVPN и проверьте скорость и удобство на своём устройстве."),
    120: ("bell", "Последний удобный момент", "Через несколько дней пробный период будет недоступен. Успейте активировать его сейчас и выберите подходящий тариф позже."),
    168: ("key", "Пробный доступ ещё можно открыть", "Напоминаем: бесплатный пробный период SbaVPN ещё не активирован. Откройте его сейчас, чтобы проверить сервис без оплаты."),
}


def trial_onboarding_text(hours):
    icon, title, body = TRIAL_ONBOARDING_MESSAGES[hours]
    return f"{icons.glyph(icon)} <b>{title}</b>\n\n{body}"


async def remind_trial_onboarding(d, uid, created, n):
    for hours in TRIAL_ONBOARDING_HOURS:
        threshold = created + hours * 3600
        if 0 <= n - threshold < 60:
            if await trial_consumed(d, uid):
                return
            user = await one(d, users, users.c.id == uid)
            if not user or user.blocked or not user.marketing:
                return
            await notify(
                d,
                uid,
                f"trial-onboarding:{uid}:{created}:{hours}",
                f"trial-onboarding:{uid}:{created}:{hours}",
            )


def reminder_text(end, current, name="Подписка", *, can_renew=True):
    date = datetime.fromtimestamp(end, timezone(timedelta(hours=3))).strftime(
        "%d.%m.%Y в %H:%M"
    )
    if end <= current:
        return f"{name} больше не действует.\n\nЧтобы снова подключиться к VPN, оформите доступ."
    prompt = (
        "Продлите доступ заранее, чтобы VPN работал без перерыва."
        if can_renew
        else "Выберите тариф, чтобы продолжить пользоваться VPN."
    )
    return f"{name} действует до {date} МСК.\n\n{prompt}"


async def remind(d, sid, uid, end, created, n, *, confirmed_expired=False):
    # A webhook may be processed after an outage; deduplicate by subscription term.
    days = 0 if confirmed_expired and end <= n else (end - n + 86399) // 86400
    if days in (0, 1, 2, 3, 7) and (not days or end - created > days * 86400):
        await notify(d, uid, f"expire:{sid}:{end}:{days}", reminder_text(end, n))


async def remind_trial(d, sid, uid, end, created, n):
    for hours in (48, 24, 10, 5):
        threshold = end - hours * 3600
        if created < threshold and 0 <= n - threshold < 60:
            await notify(
                d,
                uid,
                f"trial-reminder:{sid}:{end}:{hours}",
                f"Пробный доступ закончится через {hours} часов. Выберите подписку, чтобы продолжить пользоваться SbaVPN.",
            )


async def schedule():
    async with db.begin() as d:
        from sqlalchemy import text

        if not await d.scalar(text("select pg_try_advisory_xact_lock(182902)")):
            return
        n = now()
        from backend.automatic import RENEW_GRACE, RENEW_LEAD
        from backend.schema import topups

        await daily(d, n)
        from backend.offers import schedule as schedule_offers

        await schedule_offers(d)
        for t in (
            await d.execute(
                select(topups)
                .where(topups.c.status == "pending", topups.c.created <= n - 86400)
                .limit(100)
                .with_for_update(skip_locked=True)
            )
        ).mappings():
            await edit(
                d,
                topups,
                t.id,
                status="expired",
                reviewed=n,
                comment="Срок заявки истёк",
            )
            await notify(
                d,
                t.uid,
                f"sbp-result:{t.id}",
                f"Заявка №{t.id} закрыта через 24 часа. Если уже оплатили, обратитесь в поддержку.",
            )
            await owners(
                d,
                f"expired:{t.id}",
                f"Заявка №{t.id} истекла. Проверьте поступления и закройте внешний счёт.",
            )
        await d.execute(delete(sessions).where(sessions.c.expires <= n))
        await d.execute(
            delete(jobs).where(
                jobs.c.done,
                jobs.c.created < n - 86400 * 3,
                jobs.c.kind.in_(["check", "balance", "sync", "star_sync"]),
            )
        )
        if await one(
            d,
            orders,
            orders.c.method == "stars",
            (orders.c.status == "pending")
            | ((orders.c.status == "expired") & (orders.c.expires > n - 86400)),
        ):
            if not await one(d, jobs, jobs.c.kind == "star_sync", ~jobs.c.done):
                await enqueue(d, "star_sync", 0, f"stars:{n // 120}")
        if api_key():
            await enqueue(d, "balance", 0, f"balance:{n // 300}")
        for t, k, conds in [
            (
                orders,
                "check",
                [
                    orders.c.status == "pending",
                    (orders.c.method != "stars") | (orders.c.expires <= n),
                ],
            ),
            (
                subs,
                "sync",
                [
                    subs.c.synced < n - 3600,
                    # Catch renewals even if the provider webhook was missed.
                    (subs.c.status != "expired") | (subs.c.synced < n - 86400),
                ],
            ),
        ]:
            busy = select(jobs.c.target).where(~jobs.c.done, jobs.c.kind == k)
            # Process the least recently checked records first, even with >300 pending orders.
            last_check = (
                select(func.max(jobs.c.created))
                .where(jobs.c.kind == k, jobs.c.target == t.c.id)
                .correlate(t)
                .scalar_subquery()
            )
            for i in await d.scalars(
                select(t.c.id)
                .where(*conds, ~t.c.id.in_(busy))
                .order_by(last_check.asc().nulls_first(), t.c.id)
                .limit(300)
            ):
                await enqueue(d, k, i, f"{k}:{i}:{n // 60}")
        for s in (
            await d.execute(
                select(subs, tariffs.c.trial.label("is_trial"))
                .join(tariffs)
                .where(
                    tariffs.c.days > 0,
                    subs.c.status.in_(("active", "expired")),
                    subs.c.end <= n + 604800,
                    subs.c.end > n - 86400,
                )
            )
        ).mappings():
            if s.renew_terms and n - RENEW_GRACE < s.end <= n + RENEW_LEAD:
                await enqueue(
                    d,
                    "auto_renew",
                    s.id,
                    f"auto:{s.id}:{s.end}:{s.renew_terms['accepted']}",
                )
            if not s.is_trial or s.end <= n:
                await remind(
                    d, s.id, s.uid, s.end, s.created, n, confirmed_expired=s.end <= n
                )
            if s.is_trial and s.status == "active":
                await remind_trial(d, s.id, s.uid, s.end, s.created, n)
        for user in (
            await d.execute(
                select(users.c.id, users.c.created)
                .where(
                    users.c.marketing,
                    ~users.c.blocked,
                    users.c.created >= n - (max(TRIAL_ONBOARDING_HOURS) + 1) * 3600,
                    users.c.created <= n - min(TRIAL_ONBOARDING_HOURS) * 3600,
                )
            )
        ).mappings():
            await remind_trial_onboarding(d, user.id, user.created, n)
        for b in (
            await d.execute(
                select(casts).where(
                    ~casts.c.queued, ~casts.c.cancelled, casts.c.send_at <= n
                )
            )
        ).mappings():
            active = select(subs.c.uid).where(subs.c.status == "active", subs.c.end > n)
            q = select(users.c.id).where(users.c.marketing, ~users.c.blocked)
            if b.segment == "active":
                q = q.where(users.c.id.in_(active))
            elif b.segment == "inactive":
                q = q.where(~users.c.id.in_(active))
            elif b.segment.startswith("ids:"):
                q = q.where(
                    users.c.id.in_([int(x) for x in b.segment[4:].split(",") if x])
                )
            q = q.where(
                ~users.c.id.in_(
                    select(deliveries.c.uid).where(deliveries.c.bid == b.id)
                )
            ).limit(500)
            ids = list(await d.scalars(q))
            for uid in ids:
                await enqueue(
                    d,
                    "ad",
                    await add(d, deliveries, bid=b.id, uid=uid, status="queued"),
                )
            if len(ids) < 500:
                await edit(d, casts, b.id, queued=True)


async def main():
    mode = sys.argv[1]
    async with Bot(env("BOT_TOKEN")) as bot:
        if mode == "worker":
            await asyncio.gather(process(mode, bot), export_loop(bot))
        else:
            await process(mode, bot)


async def process(mode, bot):
    while True:
        await cache.set(mode, str(now()), ex=180)
        if mode == "scheduler":
            await schedule()
            if await cache.set("ton:poll", "1", ex=300, nx=True):
                from backend.wallet import refresh_ton

                try:
                    await refresh_ton()
                except Exception:
                    await cache.expire("ton:poll", 120)
            if await cache.set("cbr:poll", "1", ex=3600, nx=True):
                try:
                    await refresh_rate()
                except Exception:
                    await cache.expire("cbr:poll", 300)
                    async with db.begin() as d:
                        await add(d, logs, action="usd_rub", error="rate_unavailable")
            await asyncio.sleep(30)
        elif not await tick(bot):
            await asyncio.sleep(1)


if __name__ == "__main__":
    asyncio.run(main())
