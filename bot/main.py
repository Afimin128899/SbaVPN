import asyncio
import json
import re
from datetime import UTC, datetime
from html import escape

from aiogram import Bot, Dispatcher, F
from aiogram.exceptions import TelegramAPIError, TelegramBadRequest
from aiogram.filters import Command
from aiogram.types import (
    BotCommand,
    CallbackQuery,
    CopyTextButton,
    FSInputFile,
    InputMediaPhoto,
    MenuButtonWebApp,
    Message,
    PreCheckoutQuery,
    WebAppInfo,
)
from aiogram.types import InlineKeyboardButton as B
from aiogram.types import InlineKeyboardMarkup as K
from fastapi import HTTPException
from sqlalchemy import select

from backend.assets import manifest, root
from backend.auth import code_for
from backend.core import (
    cache,
    count,
    db,
    edit,
    env,
    now,
    one,
    register,
    require,
    reveal,
    rows,
    setting,
)
from backend.integrations.hexpartners import ProviderError
from backend.metrics import PERIODS, overview
from backend.sales import (
    available_trial,
    catalog,
    checkout,
    gift_link,
    owned,
    receive_gift,
    refresh_subscription,
    restore_subscriptions,
    stars,
    used_trials,
)
from backend.schema import (
    admins,
    orders,
    refs,
    roles,
    subs,
    tariffs,
    tickets,
    topups,
    users,
)
from backend.trial import CHANNEL_URL, TrialMembershipError
from backend.wallet import summary
from bot import icons
from bot.storefront import activation, details, period, shop, shop_caption, traffic

dp = Dispatcher()
commands = dict(
    start="Начать",
    version="Версия и статус иконок",
    menu="Главное меню",
    profile="Профиль",
    buy="Купить подписку",
    gift="Подарить подписку",
    trial="Пробный период",
    subscriptions="Подписки",
    help="Инструкция",
    support="Поддержка",
    settings="Настройки",
    paysupport="Помощь с оплатой",
    login="Код входа на сайт",
)


def button(text, key):
    return B(text=text, callback_data=key)


def mini(text, path):
    return B(text=text, web_app=WebAppInfo(url=env("MINI_APP_URL") + "?page=" + path))


def menu():
    return [
        [B(text="Купить VPN", callback_data="buy", style="primary")],
        [button("Подарить подписку", "gift")],
        [mini("Открыть приложение", "home")],
        [button("Мои подписки", "subscriptions"), button("Баланс и оплата", "balance")],
        [button("Промокод", "promo"), button("Пригласить друзей", "referral")],
        [button("Мой профиль", "profile"), button("Помощь", "support")],
    ]


def date(n):
    return datetime.fromtimestamp(n, UTC).strftime("%d.%m.%Y")


async def page(d, u, key):
    parts = key.split(":")
    p = parts[0]
    args = parts[1:]
    buttons = []
    text = "SbaVPN"
    storefront = p in ("buy", "terms", "term", "category")
    back = {
        "settings": "profile",
        "news": "profile",
        "plan": "buy",
        "sub": "subscriptions",
        "connect": "subscriptions",
        "paysupport": "support",
        "help": "support",
    }.get(p)
    title = dict(
        balance="Баланс и оплата",
        profile="Личный кабинет",
        subscriptions="Мои подписки",
        connect="Как подключить VPN",
        sub="Ваша подписка",
        buy="Выберите тариф",
        plan="Проверьте заказ",
        order="Статус заказа",
        promo="Применить промокод",
        referral="Пригласить друзей",
        support="Чем помочь?",
        help="Первое подключение",
        paysupport="Вопрос об оплате",
        news="Новости SbaVPN",
        settings="Настройки уведомлений",
    ).get(p, "SbaVPN")
    icon = icons.actions.get(p, "logo")

    def row(*bs):
        buttons.append(list(bs))

    if p in ("start", "menu", "home"):
        w = await summary(d, u.id)
        home = menu()
        trial = await available_trial(d, u.id)
        if trial:
            home.insert(
                1, [button(f"Пробный период · {period(trial.days)} бесплатно", "trial")]
            )
        return (
            "home",
            (
                f"{icons.glyph('logo')} <b>Добро пожаловать в SbaVPN</b>\n\n"
                "Подключите VPN за три шага\n"
                "▸ Выберите тариф\n"
                "▸ Установите приложение для своего устройства\n"
                "▸ Добавьте ссылку из раздела «Мои подписки»\n\n"
                f"{icons.glyph('wallet')} <b>Баланс</b>  {w['text']}"
            ),
            home,
        )
    if p == "gift":
        title = "🎁 Подарить подписку"
        text = "Выберите тариф. После оплаты пришлите другу одноразовую ссылку. Срок начнётся после активации."
        offset = int(args[0]) if args and args[0].isdigit() and len(args[0]) < 9 else 0
        gifts = await rows(
            d,
            select(orders)
            .where(orders.c.uid == u.id, orders.c.status == "gift")
            .order_by(orders.c.id.desc())
            .offset(offset)
            .limit(6),
        )
        for g in gifts[:5]:
            row(
                button(
                    f"Ссылка №{g['id']} · {g['snapshot']['name'][:32]}",
                    "order:" + g["ref"],
                )
            )
        if len(gifts) > 5:
            row(button("Ещё подарки", f"gift:{offset + 5}"))
        if offset:
            row(button("К новым подаркам", "gift"))
        plans = [
            t
            for t in await catalog(d, "mini")
            if not t["trial"] and t["prices"].get("stars")
        ]
        start = (
            int(args[1])
            if len(args) > 1 and args[1].isdigit() and len(args[1]) < 9
            else 0
        )
        for t in plans[start : start + 8]:
            row(
                button(
                    f"{t['name'][:25]} · {period(t['days'])} · {t['prices']['stars'] * (100 - t['discount']) // 100} ⭐",
                    f"present:{t['id']}",
                )
            )
        if start or start + 8 < len(plans):
            row(
                *(
                    [button("← Тарифы", f"gift:{offset}:{max(start - 8, 0)}")]
                    if start
                    else []
                ),
                *(
                    [button("Ещё тарифы →", f"gift:{offset}:{start + 8}")]
                    if start + 8 < len(plans)
                    else []
                ),
            )
        if not plans:
            text = "Сейчас нет тарифов для покупки в подарок через Stars."
        p = "buy"
    elif p in ("present", "sendgift"):
        require(
            len(args) == (1 if p == "present" else 2)
            and args[0].isdigit()
            and len(args[0]) < 10
        )
        tid = int(args[0])
        v = await checkout(
            d,
            u.id,
            tid,
            "stars",
            "mini",
            preview=p == "present",
            quote=args[1] if p == "sendgift" else None,
            gift=True,
        )
        if p == "sendgift":
            return await page(d, u, "order:" + v["ref"])
        t = await one(d, tariffs, tariffs.c.id == tid)
        title = "🎁 Проверьте подарок"
        text = f"{t.name} · {period(t.days)}\n{details(t)}\n\nСсылку получит покупатель. Активировать её может один другой пользователь."
        row(
            button(
                f"Оплатить подарок · {v['amount']} ⭐", f"sendgift:{tid}:{v['quote']}"
            )
        )
        p, back = "plans", "gift"
    elif p in ("receive", "claim"):
        require(len(args) == 1)
        name = await receive_gift(d, u, args[0], confirm=p == "claim")
        title = "🎁 Вам подарили подписку"
        text = name
        if p == "receive":
            text += (
                "\n\nАктивировать подписку на этом аккаунте? Ссылка сработает один раз."
            )
            row(button("Активировать подарок", "claim:" + args[0]))
        else:
            text += "\n\nПодарок принят. Сообщим, когда подписка будет готова."
            row(button("Мои подписки", "subscriptions"))
        p = "success"
    elif p == "trial":
        trial = await available_trial(d, u.id)
        if trial:
            return await page(d, u, f"plan:{trial.id}")
        title = "Пробный период"
        if await used_trials(d, u.id):
            text = "Вы уже активировали пробный доступ или ожидаете его выдачи. Откройте подписки для подключения или выберите платный тариф."
            row(button("Мои подписки", "subscriptions"))
        else:
            text = "Сейчас бесплатный пробный период недоступен. Вы можете посмотреть действующие тарифы или обратиться в поддержку."
            row(button("Поддержка", "support"))
        row(button("Выбрать тариф", "buy"))
        p = "buy"
    elif p == "balance":
        w = await summary(d, u.id)
        text = f"Баланс SbaVPN · {w['text']}\n\nВ Telegram подписки оплачиваются звёздами. Выберите тариф и откройте счёт. Если звёзд не хватает, Telegram предложит пополнить их при оплате.\n\nЗвёзды и рублёвый баланс учитываются отдельно."
        row(button("Выбрать тариф", "buy"))
        row(mini("История платежей", "history"), button("Помощь", "support"))
        p = "payment"
    elif p == "profile":
        text = f"{u.name} · ID {u.tg}\nС нами с {date(u.created)} · Аккаунт активен\nБонусы: {u.bonus}\nПриглашено: {await count(d, refs, refs.c.parent == u.id)}"
        w = await summary(d, u.id)
        text += (
            "\nБаланс: "
            + w["text"]
            + (
                "\nКурс ЦБ РФ на " + w["fx"]["date"] + " · " + w["fx"]["rate"] + " ₽/$"
                if w["fx"]
                else ""
            )
        )
        active = await count(
            d, subs, subs.c.uid == u.id, subs.c.status == "active", subs.c.end > now()
        )
        text += f"\nАктивных подписок: {active}\n\nДля входа на сайт получите одноразовый код. Он действует две минуты. Никому его не передавайте."
        row(button("Подписки", "subscriptions"), mini("Платежи", "history"))
        row(button("Настройки", "settings"), button("Новости", "news"))
        row(button("Код для входа на сайт", "login"))
    elif p in ("subscriptions", "connect"):
        text = (
            "Выберите подписку, чтобы посмотреть срок действия, скопировать ссылку или продлить доступ. Даты указаны по UTC."
            if p == "subscriptions"
            else "1. Откройте инструкцию для своего устройства.\n2. Установите указанный VPN-клиент.\n3. Выберите активную подписку и импортируйте ссылку в клиент.\n\nХраните ссылку в секрете."
        )
        for s in await rows(
            d,
            select(subs, tariffs.c.name, tariffs.c.days)
            .join(tariffs)
            .where(subs.c.uid == u.id)
            .order_by(subs.c.id.desc())
            .limit(30),
        ):
            if p == "connect" and (s["status"] != "active" or s["end"] <= now()):
                continue
            status = {
                "active": "Активна",
                "expired": "Истекла",
                "frozen": "Приостановлена",
            }.get(s["status"], "Проверить")
            row(
                button(
                    f"{s['name']} · {date(s['end']) if s['days'] else 'Навсегда'} · {status}",
                    "sub:" + str(s["id"]),
                )
            )
        if not buttons:
            text = (
                "У вас пока нет подписок.\n\nВыберите тариф по сроку и числу устройств. После активации здесь появятся ссылка для подключения, QR-код и дата окончания."
                if p == "subscriptions"
                else "Сейчас нет активной подписки. Выберите тариф или вернитесь к списку подписок для продления. Инструкцию для устройства можно посмотреть заранее."
            )
            row(button("Выбрать тариф", "buy"))
        if p == "subscriptions":
            row(button("Найти прежние подписки", "restore"))
        row(mini("Инструкции и устройства", "connect"))
        if (
            p == "subscriptions"
            and len(buttons) > 1
            and buttons[0][0].callback_data.startswith("sub:")
        ):
            row(button("Подключиться", "connect"))
    elif p == "restore":
        result = await restore_subscriptions(d, u)
        title = "Восстановление подписок"
        text = f"Добавлено подписок: {result['imported']}. Пропущено: {result['skipped']}.\n\nПроверены подписки, связанные с вашим Telegram. Если нужного тарифа нет, обратитесь в поддержку."
        if result["more"]:
            text += " Повторите поиск через 30 секунд для следующей группы."
        row(button("Мои подписки", "subscriptions"), button("Поддержка", "support"))
        p = "subscriptions"
    elif p == "sub":
        s = await owned(d, u.id, int(args[0]))
        t = await one(d, tariffs, tariffs.c.id == s.tid)
        status = {
            "active": "Активна",
            "expired": "Истекла",
            "frozen": "Приостановлена",
        }.get(s.status, "Уточните статус в поддержке")
        until = (
            "Без срока окончания"
            if not t.days
            else f"До {date(s.end)} · {max(0, (s.end - now() + 86399) // 86400)} дн."
        )
        text = f"{t.name} · {status}\n{until}\nУстройств · {s.devices}\nЛимитный трафик · {traffic(t.traffic)}"
        if s.transition:
            text += "\n\nЗавершите переход на новую сеть. В разделе устройств получите приглашение, импортируйте ссылку в VPN-клиент, обновите профиль и нажмите «Проверить переход»."
        if s.link and not s.transition and s.status == "active" and s.end > now():
            text += "\n\nУже установили клиент? Нажмите «Подключиться» или импортируйте ссылку вручную. Не пересылайте её другим людям."
            link = reveal(s.link)
            row(B(text="Подключиться", url=link, style="primary"))
            if len(link) <= 256:
                row(B(text="Скопировать ссылку", copy_text=CopyTextButton(text=link)))
        if t.days and not t.trial and not s.transition and s.status != "frozen":
            row(button("Продлить", f"plan:{t.id}:{s.id}"))
        if t.trial:
            row(button("Выбрать тариф", "buy"))
        row(mini("QR-код и устройства", f"connect&sid={s.id}"))
        row(button("Обновить данные", "sync:" + args[0]))
        p = "subscriptions"
    elif p == "sync":
        s = await owned(d, u.id, int(args[0]), True)
        await refresh_subscription(d, s)
        return await page(d, u, "sub:" + args[0])
    elif storefront:
        plans = await catalog(d, "mini")
        if any(t["trial"] for t in plans):
            used = await used_trials(d, u.id)
            plans = [t for t in plans if not t["trial"] or t["id"] not in used]
        if key == "term:0":
            icon = "infinity"
        choice = int(args[0]) if p == "term" else "terms" if p == "terms" else None
        category = int(args[0]) if p == "category" else None
        title, text, buttons, back = shop(plans, choice, category=category)
        if p != "buy" and not buttons:
            return await page(d, u, "buy")
        p = "buy"
        if not buttons:
            text = "Сейчас нет доступных тарифов для Telegram. Если вы уже оплатили подписку, проверьте историю платежей или напишите в поддержку."
            row(button("Помощь с оплатой", "paysupport"))
        elif await cache.get("promo:" + str(u.id)):
            text += "\n\nКод сохранён. Проверим его для выбранного тарифа и покажем итог до оплаты."
            row(button("Убрать промокод", "clear"))
        path = f"plans&days={choice}" if isinstance(choice, int) else "plans"
        if category is not None:
            path = f"plans&category={category}"
        row(mini("Открыть в приложении", path))
    elif p in ("plan", "pay"):
        tid = int(args[0])
        renew = (int(args[1]) or None) if len(args) > 1 else None
        category_suffix = ":category" if p == "plan" and args[-1] == "category" else ""
        if p == "pay":
            require(len(args) == 3, "Выберите тариф заново")
        t = await one(d, tariffs, tariffs.c.id == tid)
        require(t, "Тариф недоступен")
        code = "" if t.trial else await cache.get("promo:" + str(u.id)) or ""
        try:
            v = await checkout(
                d,
                u.id,
                tid,
                "stars",
                "mini",
                code,
                renew,
                preview=p == "plan",
                quote=args[2] if p == "pay" else None,
            )
        except TrialMembershipError as exc:
            if exc.status_code == 403:
                row(B(text="Подписаться на канал", url=CHANNEL_URL))
            row(button("Проверить и активировать", key))
            row(button("Главное меню", "menu"))
            return "membership", escape(exc.detail), buttons
        except HTTPException as exc:
            if not code or "промокод" not in str(exc.detail).lower():
                raise
            return await page(d, u, f"promo:{tid}:{renew or 0}{category_suffix}:error")
        if p == "pay":
            if code:
                await cache.delete("promo:" + str(u.id))
            return await page(d, u, "order:" + v["ref"])
        if t.trial:
            title = "Пробный период"
        if not t.trial:
            back = f"category:{tid}" if category_suffix else f"term:{t.days}"
        text = f"{t.name} · {period(t.days)}\n{details(t)}"
        if t.description:
            text += "\n\n" + t.description[:350]
        if v["extra"]:
            text += f"\nДополнительных дней · {v['extra']}"
        text += f"\n\nИтого · {v['amount']} ⭐" if v["amount"] else "\n\nБесплатно"
        row(
            B(
                text=f"Оплатить · {v['amount']} ⭐" if v["amount"] else "Активировать",
                callback_data=f"pay:{tid}:{renew or 0}:{v['quote']}",
                style="primary",
            )
        )
        if renew:
            title = "Продление подписки"
            back = f"sub:{renew}"
        if code:
            text += "\n\nПромокод применён. Итог уже учитывает его условия."
        text += (
            "\n\nСледующим шагом откроется заказ. Дождитесь счёта и подтвердите оплату в Telegram."
            if v["amount"]
            else "\n\nОплата не требуется. Нажмите «Активировать», чтобы оформить подписку."
        )
        if not t.trial:
            row(
                button(
                    "Изменить промокод" if code else "Промокод",
                    f"promo:{tid}:{renew or 0}{category_suffix}",
                )
            )
        if code:
            row(button("Убрать промокод", f"clear:{tid}:{renew or 0}{category_suffix}"))
        p = "renew" if renew else "plans"
    elif p == "order":
        o = await one(d, orders, orders.c.ref == args[0], orders.c.uid == u.id)
        require(o)
        if o.status == "gift":
            link = gift_link(o)
            return (
                "success",
                f"<b>🎁 Подарок №{o.id} · {escape(o.snapshot['name'])}</b>\n\nПередайте ссылку лично получателю. Она действует один раз.\n\n{link}",
                [
                    [B(text="Скопировать ссылку", copy_text=CopyTextButton(text=link))],
                    [button("Мои подарки", "gift"), button("Меню", "menu")],
                ],
            )
        if o.snapshot.get("recipient"):
            return (
                "success",
                "🎁 Получатель принял подарок.",
                [[button("Мои подарки", "gift"), button("Меню", "menu")]],
            )
        if o.status == "issued" and o.issued:
            s = await owned(d, u.id, o.issued)
            if s.status == "active" and s.end > now():
                t = await one(d, tariffs, tariffs.c.id == s.tid)
                body, actions = activation(s, t, o.renew)
                heading, _, rest = body.partition("\n\n")
                return (
                    "active",
                    f"{icons.glyph('check')} <b>{escape(heading)}</b>\n\n{escape(rest)}",
                    actions,
                )
        text = {
            "pending": "Готовим счёт. Обновите статус через несколько секунд.",
            "issued": "Подписка активирована. Откройте «Подписки», выберите тариф и скопируйте личную ссылку для подключения.",
            "paid": "Заказ подтверждён. Готовим подписку. Повторно платить не нужно. Через минуту обновите статус.",
            "expired": "Срок оплаты истёк",
            "cancelled": "Платёж отменён",
        }.get(o.status, "Проверьте историю")
        if (
            o.status == "pending"
            and o.method == "stars"
            and o.url
            and o.expires > now()
        ):
            text = "Счёт готов. Подтвердите оплату в Telegram, затем обновите статус. Если звёзды уже списаны, не платите повторно."
            row(B(text=f"Оплатить {o.amount} ⭐", url=o.url))
        title = f"Заказ №{o.id}"
        if o.status in ("expired", "cancelled"):
            text += "\n\nЕсли списания не было, выберите тариф заново. Если звёзды списаны, сообщите поддержке номер заказа."
            row(button("Выбрать тариф", "buy"))
        row(button("Помощь с оплатой", "paysupport"))
        if o.status in ("pending", "paid"):
            row(button("Обновить статус", key))
        row(button("Подписки", "subscriptions"))
        p = {
            "issued": "active",
            "paid": "success",
            "expired": "error",
            "cancelled": "error",
        }.get(o.status, "waiting")
    elif p in ("promo", "clear"):
        target = f"plan:{int(args[0])}:{int(args[1])}" if len(args) >= 2 else "buy"
        if "category" in args[2:]:
            target += ":category"
            back = target
        if p == "clear":
            await cache.delete("promo:" + str(u.id))
            return await page(d, u, target)
        await cache.set("input:" + str(u.id), target, ex=180)
        text = "Отправьте код одним сообщением в течение трёх минут. Проверим срок действия и условия для вашего тарифа. Скидку или дополнительные дни вы увидите до оплаты."
        if "error" in args[2:]:
            text = (
                "Код не подходит для этого заказа или лимит активаций исчерпан. Проверьте написание и условия акции.\n\n"
                + text
            )
        row(
            button(
                "Продолжить без кода",
                "clear" + target[4:] if target.startswith("plan:") else "clear",
            )
        )
    elif p == "referral":
        link = f"https://t.me/{env('BOT_USERNAME')}?start=ref_{u.invite}"
        row(B(text="Скопировать ссылку", copy_text=CopyTextButton(text=link)))
        text = f"Отправьте другу личную ссылку\n\nhttps://t.me/{env('BOT_USERNAME')}?start=ref_{u.invite}\nПриглашено: {await count(d, refs, refs.c.parent == u.id)} · Бонусы: {u.bonus}"
        cfg = await setting(d, "referral")
        text += "\n\nДругу нужно впервые запустить бота по вашей ссылке. "
        if cfg:
            text += f"Бонусы начисляются за подходящие оплаченные заказы. Срок ожидания в днях: {cfg.get('hold', 0)}."
            if cfg.get("percent"):
                text += f"\nВознаграждение: {cfg['percent']}% для платежей в {cfg.get('currency', '')}."
        else:
            text += "Сейчас начисление новых бонусов не настроено."
    elif p in ("paysupport", "support", "help"):
        if p == "support":
            text = "Выберите тему или создайте обращение. В обращении укажите устройство, что вы пытались сделать и на каком шаге возникла ошибка.\n\nНе отправляйте коды входа и ссылки подписки."
            row(button("Подключение", "help"), button("Оплата", "paysupport"))
        elif p == "help":
            text = "Откройте инструкцию для своей системы и установите указанный клиент. В разделе «Мои подписки» скопируйте ссылку и добавьте её в клиент.\n\nЕсли соединение не устанавливается, проверьте срок подписки и обновите её данные."
            row(
                mini("Инструкции по устройствам", "connect"),
                button("Мои подписки", "subscriptions"),
            )
        else:
            text = "Откройте историю платежей и проверьте статус заказа. Если звёзды списаны, а доступ не появился, не оплачивайте повторно.\n\nВ обращении укажите номер заказа, сумму и время списания."
            row(mini("История платежей", "history"))
        row(mini("Создать обращение", "support"))
        p = {"help": "faq", "paysupport": "payment"}.get(p, "support")
    elif p == "news":
        text = (await setting(d, "content")).get("news", "")[:900]
        if not text.strip():
            text = "Новых публикаций пока нет. Здесь появятся объявления об изменениях тарифов, обновлениях сервиса и технических работах."
        if env("NEWS_CHANNEL"):
            row(B(text="Канал", url="https://t.me/" + env("NEWS_CHANNEL")))
    elif p == "settings":
        text = "Выберите, какие сообщения получать. Нажмите на строку, чтобы изменить настройку.\n\nНапоминания помогут продлить доступ вовремя. Рассылки включают новости и предложения. Сообщения о заказах и ответы поддержки приходят отдельно."
        for k, title in [("alerts", "О сроке действия"), ("marketing", "Рассылки")]:
            row(button(title + (" · Вкл" if u[k] else " · Выкл"), "toggle:" + k))
    elif p == "toggle":
        require(args[0] in ("alerts", "marketing"))
        await edit(d, users, u.id, **{args[0]: not u[args[0]]})
        return await page(d, await one(d, users, users.c.id == u.id), "settings")
    else:
        return await page(d, u, "menu")
    if back:
        row(button("Назад", back))
    row(button("Главное меню", "menu"))
    caption = shop_caption(text) if storefront else escape(text[:960])
    return (
        p,
        f"{icons.glyph(icon)} <b>{escape(title)}</b>\n\n{caption}",
        buttons,
    )


async def display(m, u, key, editing):
    async with db.begin() as d:
        user = await register(
            d,
            u.id,
            u.first_name,
            u.username,
            key[10:] if key.startswith("start ref_") else "",
        )
        key = "receive:" + key[11:] if key.startswith("start gift_") else key.split()[0]
        if key == "login":
            code = await code_for(user.id)
            await m.answer(
                f"Код на 2 минуты для {env('DOMAIN')}:\n{code}\nНикому не сообщайте код.",
                protect_content=True,
            )
            return
        if key != "input":
            await cache.delete("input:" + str(user.id))
        if key == "input" and (target := await cache.getdel("input:" + str(user.id))):
            if m.text == "-":
                await cache.delete("promo:" + str(user.id))
            else:
                await cache.set("promo:" + str(user.id), m.text.strip()[:64], ex=900)
            key = target if target.startswith("plan:") else "buy"
        section, text, buttons = await page(d, user, key)
        file = root / (await manifest(d))[section]
    ck = f"photo:{m.bot.id}:{file.name}:{file.stat().st_mtime_ns}"
    cached = await cache.get(ck)
    mode = "HTML"

    async def send(rows, custom):
        kb = K(inline_keyboard=rows)
        caption = text if custom else re.sub(r"</?tg-emoji[^>]*>", "", text)
        for photo in ([cached] if cached else []) + [FSInputFile(file)]:
            try:
                if editing:
                    return await m.edit_media(
                        InputMediaPhoto(media=photo, caption=caption, parse_mode=mode),
                        reply_markup=kb,
                    )
                return await m.answer_photo(
                    photo, caption=caption, parse_mode=mode, reply_markup=kb
                )
            except TelegramBadRequest as exc:
                error = exc.message.lower()
                if "not modified" in error:
                    return
                if (
                    "message to edit not found" in error
                    or "message can't be edited" in error
                ):
                    return await m.answer_photo(
                        photo, caption=caption, parse_mode=mode, reply_markup=kb
                    )
                if isinstance(photo, str) and (
                    "file" in error or "identifier" in error
                ):
                    continue
                raise

    r = await icons.with_icons(buttons, send)
    if isinstance(r, Message) and r.photo:
        await cache.set(ck, r.photo[-1].file_id)


async def route(m, u, key, editing=False):
    if m.chat.type != "private":
        return
    if not await cache.set("click:" + str(u.id), "1", nx=True, px=450):
        return
    try:
        await display(m, u, key, editing)
    except (HTTPException, ProviderError) as e:

        async def error(rows, custom):
            await m.answer(detail, reply_markup=K(inline_keyboard=rows))

        detail = e.detail if isinstance(e, HTTPException) else e.public
        await icons.with_icons(
            [[button("Помощь", "support"), button("Меню", "menu")]], error
        )


@dp.message(F.successful_payment)
async def payment(m: Message):
    p = m.successful_payment
    async with db.begin() as d:
        await stars(
            d,
            m.from_user.id,
            p.invoice_payload,
            p.total_amount,
            p.currency,
            p.telegram_payment_charge_id,
        )


@dp.pre_checkout_query()
async def pre(q: PreCheckoutQuery):
    try:
        async with db.begin() as d:
            await stars(
                d, q.from_user.id, q.invoice_payload, q.total_amount, q.currency
            )
    except Exception:
        return await q.answer(ok=False, error_message="Счёт недействителен")
    await q.answer(ok=True)


@dp.callback_query(F.data.startswith("report:"))
async def report_click(q: CallbackQuery):
    if (
        not isinstance(q.message, Message)
        or q.message.chat.type != "private"
        or str(q.from_user.id) not in env("ADMIN_IDS", "").replace(" ", "").split(",")
    ):
        return await q.answer("Нет доступа")
    days = next((k for k in PERIODS if q.data == f"report:{k}"), None)
    if days is None:
        return await q.answer("Неизвестный период")
    await q.answer("Обновляю статистику")
    await show_admin(q.message, q.from_user.id, days, editing=True)


@dp.callback_query()
async def click(q: CallbackQuery):
    await q.answer()
    if isinstance(q.message, Message):
        await route(q.message, q.from_user, q.data or "menu", True)


VERSION = "0.9.2"


def is_admin(m):
    return m.chat.type == "private" and str(m.from_user.id) in env(
        "ADMIN_IDS", ""
    ).replace(" ", "").split(",")


async def admin_dashboard(d, tg, days=1):
    role = await d.scalar(
        select(roles.c.role)
        .select_from(users.join(admins).join(roles))
        .where(users.c.tg == tg, ~users.c.blocked, admins.c.enabled)
    )
    if role not in ("owner", "support"):
        return "Нет активной учётной записи администратора.", None
    url = env("ADMIN_URL") or f"https://{env('DOMAIN')}/admin/"
    summary = f"SbaVPN · Управление\n\nОткрытых обращений · {await count(d, tickets, ~tickets.c.closed)}"
    links = [("Поддержка", "support_tickets")]
    if role == "owner":
        m = await overview(d, days)
        summary = (
            f"SbaVPN · {PERIODS[days]} · МСК\n"
            f"Новых пользователей · {m['joined']}\n"
            f"Пробников активировано · {m['activated']}\n"
            f"Оплачено заказов · {m['purchases']} у {m['buyers']} покупателей\n"
            f"Новых · {m['purchases'] - m['renewals'] - m['gifts']}  ·  Продлений · {m['renewals']}  ·  Подарков · {m['gifts']}\n"
            f"Сумма оплат · {', '.join(m['revenue']) or '0'}\n\n"
            f"Сейчас · {m['total_users']} пользователей\n"
            f"Активных подписок · {m['regular'] + m['trials']} у {m['subscribers']} пользователей\n"
            f"Без пробных · {m['regular']}  ·  Пробных · {m['trials']}\n"
            f"Истекут за 24 ч · {m['ending']}  ·  Заморожено · {m['frozen']}\n"
            f"Подарков к активации · {await count(d, orders, orders.c.status == 'gift')}\n"
            f"Заявок СБП · {await count(d, topups, topups.c.status == 'pending')}  ·  Обращений · {await count(d, tickets, ~tickets.c.closed)}"
        )
        links += [
            ("Заявки СБП", "sbp_requests"),
            ("Пользователи", "users"),
            ("Подписки", "subscriptions"),
            ("Тарифы", "tariffs"),
            ("Промокоды", "promo_codes"),
            ("Заказы", "orders"),
            ("Платежи", "payments"),
            ("Способы оплаты", "payment_providers"),
            ("Баланс", "wallet_entries"),
            ("Рефералы", "referrals"),
            ("Рассылки", "broadcasts"),
            ("Пост в канал", "channel"),
            ("Настройки", "settings"),
            ("Баннеры", "assets"),
            ("Администраторы", "admins"),
            ("Журнал", "audit_logs"),
            ("Задачи", "background_jobs"),
            ("Резервные копии", "backup"),
        ]
    buttons = [B(text=label, url=url + "?section=" + key) for label, key in links]
    if role == "owner":
        buttons = [
            B(
                text=label,
                callback_data=f"report:{period}",
                style="primary" if period == days else None,
            )
            for period, label in PERIODS.items()
        ] + buttons
    return (
        summary + "\n\nВыберите раздел. Для изменения настроек войдите в веб-панель.",
        K(inline_keyboard=[buttons[i : i + 2] for i in range(0, len(buttons), 2)]),
    )


@dp.message(Command("admin"))
async def admin_command(m: Message):
    if not is_admin(m):
        return
    await show_admin(m, m.from_user.id)


async def show_admin(m, tg, days=1, editing=False):
    async with db.begin() as d:
        text, markup = await admin_dashboard(d, tg, days)

    async def send(rows, custom):
        kb = K(inline_keyboard=rows) if rows else None
        if editing:
            try:
                return await m.edit_text(text, reply_markup=kb)
            except TelegramBadRequest as exc:
                if "message is not modified" not in exc.message.lower():
                    raise
                return
        return await m.answer(text, reply_markup=kb, protect_content=True)

    await icons.with_icons(markup.inline_keyboard if markup else [], send)


@dp.message(Command("version"))
async def version(m: Message):
    if m.chat.type == "private":
        await m.answer(
            f"SbaVPN {VERSION} · Загружено иконок: {len(icons.ids)}/{len(icons.files)}"
        )


@dp.message(Command("icons"))
async def publish_icons(m: Message):
    if m.chat.type != "private":
        return
    if not is_admin(m):
        await m.answer(
            f"Команда доступна администратору. Ваш Telegram ID {m.from_user.id}. Проверьте ADMIN_IDS в .env и пересоздайте контейнер бота."
        )
        return
    try:
        link = await icons.load_icons(m.bot, m.from_user.id)
    except TelegramAPIError as exc:
        await m.answer(
            f"SbaVPN {VERSION} · Не удалось загрузить набор. Ответ Telegram: "
            + exc.message[:160]
            + "\nПовторите /icons после устранения ошибки."
        )
        return
    await cache.set(f"icons:{m.bot.id}", json.dumps(icons.ids))
    if not icons.ids:
        await m.answer("Telegram не вернул ID эмодзи. Проверьте набор " + link)
        return
    # Test a callback alone. Errors from WebApp URLs and caption markup must
    # not be misdiagnosed as a missing Premium subscription.
    sample = icons.decorate([[button("Главное меню", "menu")]])[0][0]
    if not sample.icon_custom_emoji_id:
        await m.answer("В наборе отсутствует иконка меню. " + link)
        return
    try:
        probe = await m.answer(
            f"SbaVPN {VERSION} · Загружено {len(icons.ids)} из {len(icons.files)}\n{link}",
            reply_markup=K(inline_keyboard=[[sample]]),
        )
    except TelegramBadRequest as exc:
        await m.answer(
            "Telegram отклонил тестовую кнопку. "
            + exc.message[:160]
            + "\nПроверьте Premium владельца бота или дополнительное имя на Fragment.\n"
            + link
        )
        return
    if isinstance(probe, Message):
        accepted = probe.reply_markup and any(
            b.icon_custom_emoji_id == sample.icon_custom_emoji_id
            for row in probe.reply_markup.inline_keyboard
            for b in row
        )
        await m.answer(
            "Telegram вернул кнопку с ID иконки. Откройте /start для нового меню."
            if accepted
            else "Telegram вернул кнопку без ID иконки. Проверьте Premium именно у владельца бота или дополнительное имя на Fragment. Обычные эмодзи останутся доступны."
        )


@dp.message(F.text)
async def msg(m: Message):
    if (
        is_admin(m)
        and not icons.ids
        and m.text.partition(" ")[0].partition("@")[0] == "/start"
    ):
        await publish_icons(m)
    await route(
        m,
        m.from_user,
        m.text[1:].replace("@" + env("BOT_USERNAME"), "")
        if m.text.startswith("/")
        else "input",
    )


async def main():
    async with Bot(env("BOT_TOKEN")) as bot:
        try:
            await icons.load_icons(bot)
            await cache.set(f"icons:{bot.id}", json.dumps(icons.ids))
        except TelegramAPIError:
            icons.ids.update(json.loads(await cache.get(f"icons:{bot.id}") or "{}"))
        print(
            f"SbaVPN {VERSION} · icons={len(icons.ids)}/{len(icons.files)}", flush=True
        )
        await bot.set_my_commands(
            [BotCommand(command=k, description=v) for k, v in commands.items()]
        )
        url = env("MINI_APP_URL")
        if url.startswith("https://"):
            try:
                current = await bot.get_chat_menu_button()
                if (
                    not isinstance(current, MenuButtonWebApp)
                    or current.web_app.url != url
                ):
                    await bot.set_chat_menu_button(
                        menu_button=MenuButtonWebApp(
                            text="Открыть", web_app=WebAppInfo(url=url)
                        )
                    )
            except TelegramAPIError:
                print(
                    "Не удалось настроить кнопку Mini App. Откройте приложение через /menu.",
                    flush=True,
                )
        await dp.start_polling(bot, handle_as_tasks=False)


if __name__ == "__main__":
    asyncio.run(main())
