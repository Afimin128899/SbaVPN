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

from backend.access import (
    access_open,
    deadline,
    recent_notices,
    renewable,
    subscription_state,
)
from backend.assets import manifest, root
from backend.auth import code_for
from backend.connect import profile_links
from backend.core import (
    add,
    cache,
    count,
    db,
    edit,
    env,
    now,
    one,
    register,
    require,
    rows,
    setting,
)
from backend.diagnostics import refresh_status
from backend.funding import PACKS, credits, funding
from backend.integrations.hexpartners import ProviderError
from backend.metrics import PERIODS, overview
from backend.referrals import referral_info, request_payout
from backend.sales import (
    available_trial,
    catalog,
    checkout,
    gift_link,
    methods,
    owned,
    receive_gift,
    restore_subscriptions,
    rub_catalog,
    stars,
    trial_consumed,
    used_trials,
)
from backend.schema import (
    admins,
    audit,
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
from backend.wallet import display as wallet_amount
from backend.wallet import summary
from bot import admin_panel, icons, invites, presentation, rubles
from bot.connection import button, diagnose, guide, qr_card
from bot.storefront import (
    activation,
    details,
    link_buttons,
    period,
    price_label,
    shop,
    shop_caption,
    traffic,
)

dp = Dispatcher()
commands = dict(
    start="Начать",
    menu="Главное меню",
    profile="Профиль",
    balance="Баланс и оплата",
    fund="Пополнить баланс",
    buy="Купить подписку",
    gift="Подарить подписку",
    trial="Пробный период",
    subscriptions="Подписки",
    help="Инструкция",
    support="Поддержка",
    settings="Настройки",
    paysupport="Помощь с оплатой",
)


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
        settings="Настройки",
    ).get(p, "SbaVPN")
    icon = icons.actions.get(p, "logo")

    def row(*bs):
        buttons.append(list(bs))

    if p in ("start", "menu", "home"):
        w = await summary(d, u.id)
        home = menu()
        if await rubles.enabled(d):
            home[3][1] = button("Пополнить баланс", "fund")
            w["text"] = rubles.rub(w["kopecks"])
        units = await credits(d, u.id)
        if units:
            w["text"] += f" · {units} ед. в боте"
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
            for t in await catalog(d, "gift")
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
        if await trial_consumed(d, u.id):
            text = "Вы уже активировали пробный доступ, ожидаете выдачи или пользовались SbaVPN. Пробный доступ только до первого подключения."
            row(button("Мои подписки", "subscriptions"))
        else:
            text = "Сейчас бесплатный пробный период недоступен. Вы можете посмотреть действующие тарифы или обратиться в поддержку."
            row(button("Поддержка", "support"))
        row(button("Выбрать тариф", "buy"))
        p = "buy"
    elif p in (
        "manual",
        "requestcrypto",
        "starpack",
        "sum",
        "amount",
        "customrub",
        "sbprub",
        "sbpcreate",
        "sbpinfo",
        "cancelbill",
        "closebill",
        *rubles.GATES,
    ) or (p == "fund" and await rubles.enabled(d)):
        result = await rubles.screen(d, u, p, args)
        if isinstance(result, str):
            return await page(d, u, "order:" + result)
        title, text, buttons, back, p = result
    elif p == "finish":
        from uuid import uuid4

        from backend.automatic import read_offer

        token = args[0]
        if len(args) > 1:
            raw = await cache.get("step:" + args[1])
            require(raw, "Время оплаты истекло. Откройте тариф заново.")
            expected, key = json.loads(raw)
            require(expected == token)
        data = await read_offer(u.id, token)
        if len(args) == 1:
            key = f"sum:{data['rub']}"
        action, *values = key.split(":")
        result = await rubles.screen(d, u, action, values, token)
        if isinstance(result, str):
            return await page(d, u, "order:" + result)
        title, text, buttons, back, p = result
        if p not in ("sbp", "crypto") or action not in ("sbpcreate", "requestcrypto"):
            text += f"\n\nПосле зачисления автоматически спишем {rubles.rub(data['amount'])} за выбранную подписку. Остаток сохранится на балансе."
            for line in buttons:
                for b in line:
                    if b.callback_data and b.callback_data.split(":")[0] in (
                        *rubles.GATES,
                        "manual",
                        "requestcrypto",
                        "sbprub",
                        "sbpcreate",
                        "starpack",
                    ):
                        step = uuid4().hex[:20]
                        await cache.set(
                            "step:" + step, json.dumps([token, b.callback_data]), ex=600
                        )
                        b.callback_data = f"finish:{token}:{step}"
            back = f"plan:{data['tid']}:{data['renew'] or 0}"
    elif p in ("renewset", "renewask"):
        from backend.automatic import configure, price

        s = await owned(d, u.id, int(args[0]))
        if p == "renewset":
            require(args[1] == "0" or await rubles.enabled(d))
            await configure(d, u.id, s.id, int(args[1]), int(args[2]))
            return await page(d, u, f"sub:{s.id}")
        t = await one(d, tariffs, tariffs.c.id == s.tid)
        title = "Автопродление"
        text = f"«{t.name}» · {t.days} дн.\nВ последний час каждого срока спишем с вашего баланса до {rubles.rub(price(t))}. Если средств не хватит или цена вырастет, автопродление отключится. Отключить его можно в карточке подписки."
        row(rubles.primary("Согласен, включить", f"renewset:{s.id}:{price(t)}:{t.id}"))
        back = f"sub:{s.id}"
        p = "renew"
    elif p == "rubpay":
        require(
            await rubles.enabled(d)
            and len(args) == 3
            and args[0].isdigit()
            and args[1].isdigit(),
            "Откройте тариф заново",
        )
        promo = await cache.get("promo:" + str(u.id)) or ""
        paid_order = await checkout(
            d,
            u.id,
            int(args[0]),
            "wallet",
            "rub_chat",
            promo,
            int(args[1]) or None,
            quote=args[2],
        )
        if promo:
            await cache.delete("promo:" + str(u.id))
        return await page(d, u, "order:" + paid_order["ref"])
    elif p in ("balance", "fund") and await rub_catalog(d):
        w = await summary(d, u.id)
        title = "Рублёвый баланс"
        text = f"Доступно · {wallet_amount(w['kopecks'], None)}\n\nЗдесь отображается общий баланс вашего аккаунта. Рублёвые операции доступны в личном кабинете сайта."
        if await rubles.enabled(d):
            text = f"Доступно · {rubles.rub(w['kopecks'])}\n\nВыберите тариф для покупки или продлите действующую подписку."
            row(rubles.primary("Пополнить баланс", "fund"))
            row(mini("Пополнить в приложении", "fund"))
        available = await credits(d, u.id)
        if available:
            text += f"\n\nРанее оплаченные единицы · {available}. Их можно использовать в карточке тарифа."
        row(button("Обновить баланс", "balance"), button("История платежей", "history"))
        row(button("Тарифы", "buy"), button("Помощь", "paysupport"))
        p = "payment"
    elif p in ("balance", "fund"):
        w = await summary(d, u.id)
        available = await credits(d, u.id)
        enabled = "stars" in await methods(d, "mini")
        text = f"Для покупок в боте · {available} ед.\nБаланс сайта · {wallet_amount(w['kopecks'], None)}\n\n1 ⭐ даёт 1 единицу SbaVPN. Единицы можно потратить на подписку или продление в боте. Вывести или перевести их нельзя."
        if p == "fund":
            require(enabled, "Оплата звёздами пока недоступна")
            if args:
                require(len(args) == 1 and args[0] in {str(n) for n in PACKS})
                v = await funding(d, u.id, "stars", int(args[0]), bot=True)
                return await page(d, u, "order:" + v["ref"])
            title = "Пополнить баланс"
            back = "balance"
            text += "\n\nВыберите сумму. Telegram запросит подтверждение платежа."
            for i in range(0, len(PACKS), 2):
                row(*(button(f"{n} ⭐", f"fund:{n}") for n in PACKS[i : i + 2]))
        else:
            if enabled:
                row(B(text="Пополнить баланс", callback_data="fund", style="primary"))
            row(button("Выбрать тариф", "buy"))
            row(button("История платежей", "history"), button("Помощь", "support"))
        p = "payment"
    elif p == "profile":
        text = f"{u.name} · ID {u.tg}\nС нами с {date(u.created)} · Аккаунт активен\nПриглашено: {await count(d, refs, refs.c.parent == u.id)}"
        w = await summary(d, u.id)
        text += "\nБаланс: " + wallet_amount(w["kopecks"], None)
        if available := await credits(d, u.id):
            text += f"\nПредоплата · {available} ед."
        active = await count(
            d, subs, subs.c.uid == u.id, subs.c.status == "active", subs.c.end > now()
        )
        text += f"\nАктивных подписок: {active}"
        if await rubles.enabled(d):
            row(rubles.primary("Пополнить баланс", "fund"))
        row(button("Подписки", "subscriptions"), button("Платежи", "history"))
        row(button("Настройки", "settings"), button("Новости", "news"))

    elif p == "guide":
        title, text, buttons, back = await guide(d, u.id, args)
        p = "connect"
    elif p == "diagnose" and args:
        require(re.fullmatch(r"[1-9][0-9]{0,9}", args[0]), "Откройте подписку заново")
        sid = int(args[0])
        title, back, p = "Диагностика", f"sub:{sid}", "connect"
        text, actions = await diagnose(d, u, sid)
        buttons.extend(actions)
        row(mini("Написать в поддержку", "support"))
    elif p in ("subscriptions", "connect", "diagnose"):
        text = (
            "Выберите подписку, чтобы посмотреть срок действия, скопировать ссылку или продлить доступ. Даты указаны по Москве."
            if p == "subscriptions"
            else "1. Откройте инструкцию для своего устройства.\n2. Установите указанный VPN-клиент.\n3. Выберите активную подписку и импортируйте ссылку в клиент.\n\nХраните ссылку в секрете."
        )
        if p == "diagnose":
            title, back = "Диагностика", "help"
            text = "Выберите подписку. Проверим срок доступа, белые списки и свободные места."
        stamp = now()
        for s in await rows(
            d,
            select(subs, tariffs.c.name, tariffs.c.days)
            .join(tariffs)
            .where(subs.c.uid == u.id)
            .order_by(subs.c.id.desc())
            .limit(30),
        ):
            if p == "connect" and not access_open(s["status"], s["end"], stamp):
                continue
            status = {
                "active": "Активна",
                "expired": "Истекла",
                "frozen": "Приостановлена",
            }.get(
                subscription_state(s["status"], s["end"], s["days"], stamp), "Проверить"
            )
            until = (
                ("Срок уточняется" if s["end"] <= 0 else deadline(s["end"], short=True))
                if s["days"]
                else "Навсегда"
            )
            row(
                button(
                    f"{s['name']} · {until} · {status}",
                    ("diagnose:" if p == "diagnose" else "sub:") + str(s["id"]),
                )
            )
        if not buttons:
            text = (
                "У вас пока нет подписок.\n\nВыберите тариф по сроку и числу устройств. После активации здесь появятся ссылка для подключения, QR-код и дата окончания."
                if p == "subscriptions"
                else "Сейчас нет активной подписки. Выберите тариф или вернитесь к списку подписок для продления. Инструкцию для устройства можно посмотреть заранее."
            )
            row(button("Выбрать тариф", "buy"))
        if p == "diagnose":
            p = "connect"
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
    elif p in ("upgrade", "upgradequote"):
        from backend.traffic import upgrade_offer, upgrade_targets

        sid = int(args[0])
        s = await owned(d, u.id, sid)
        t = await one(d, tariffs, tariffs.c.id == s.tid)
        back = f"sub:{sid}"
        title = "Смена тарифа"
        if p == "upgrade":
            text = "Выберите тариф с большим числом устройств. Доплату покажем до списания."
            for target in await upgrade_targets(d, s, t):
                row(
                    button(
                        f"{target.name} · до {target.devices} устр.",
                        f"upgradequote:{sid}:{target.id}",
                    )
                )
            if not buttons:
                text = "Для этой подписки нет доступных вариантов."
        else:
            ref, offer = await upgrade_offer(d, u.id, sid, int(args[1]), True)
            text = f"{offer['name']} · {offer['days']} дн.\nСрок начнётся заново с момента смены тарифа.\nДоплата · {rubles.rub(offer['amount'])}"
            short = offer["amount"] - (await summary(d, u.id))["kopecks"]
            if short > 0:
                row(await rubles.shortfall(d, short))
            else:
                row(rubles.primary("Подтвердить списание", "packpay:" + ref))
            back = f"upgrade:{sid}"
        p = "subscriptions"
    elif p == "packs":
        from backend.traffic import offers

        sid = int(args[0])
        choices = await offers(d, u.id, sid, True)
        title = "Белые списки"
        text = (
            "Выберите пакет. Указанная сумма спишется с баланса после подтверждения."
            if choices
            else "Сейчас нет доступных пакетов. Попробуйте позже."
        )
        for pack in choices:
            row(
                button(
                    f"{pack['gb']} ГБ · {rubles.rub(pack['amount'])}",
                    "pack:" + pack["quote"],
                )
            )
        back = f"sub:{sid}"
        p = "subscriptions"
    elif p == "pack":
        raw = await cache.get("pack:" + args[0])
        require(raw, "Цена устарела. Выберите пакет заново.")
        owner, sid, pack, chat, test = json.loads(raw)
        require(owner == u.id and chat)
        title = "Проверка заказа"
        text = f"Белые списки · {pack['gb']} ГБ\nСтоимость · {rubles.rub(pack['amount'])}\nБаланс · {rubles.rub((await summary(d, u.id))['kopecks'])}"
        if (await summary(d, u.id))["kopecks"] >= pack["amount"]:
            row(
                rubles.primary(
                    "Списать " + rubles.rub(pack["amount"]), "packpay:" + args[0]
                )
            )
        else:
            row(
                await rubles.shortfall(
                    d, pack["amount"] - (await summary(d, u.id))["kopecks"]
                )
            )
        p = "subscriptions"
        back = f"packs:{sid}"
    elif p == "packpay":
        from backend.traffic import purchase

        result = await purchase(d, u.id, args[0], True)
        title = "Заказ"
        text = {
            "pending": "Выполняем заказ. Пришлём уведомление, когда всё будет готово.",
            "issued": "Заказ уже выполнен.",
            "refunded": "Деньги возвращены на баланс.",
        }[result["status"]]
        row(button("Моя подписка", f"sub:{result['sid']}"))
        p = "subscriptions"
    elif p == "sub":
        s = await owned(d, u.id, int(args[0]))
        t = await one(d, tariffs, tariffs.c.id == s.tid)
        stamp = now()
        state = subscription_state(s.status, s.end, t.days, stamp)
        active = access_open(s.status, s.end, stamp)
        can_renew = renewable(s.status, s.end, t, s.transition)
        status = {
            "active": "Активна",
            "expired": "Истекла",
            "frozen": "Приостановлена",
        }.get(state, "Уточните статус в поддержке")
        until = "Без срока окончания"
        if t.days:
            until = (
                f"До {deadline(s.end)}"
                if s.end > 0
                else "Дата окончания пока неизвестна"
            )
            if active:
                until += f" · {(s.end - stamp + 86399) // 86400} дн."
        text = f"{t.name} · {status}\n{until}\nУстройств · {s.devices}\nБелые списки · {traffic(s.traffic_cap or t.traffic)}"
        if s.traffic_cap:
            left = max(0, s.traffic_cap - s.used)
            bars = round(10 * left / s.traffic_cap)
            text += f"\n{'▰' * bars}{'▱' * (10 - bars)} Осталось {left / 2**30:.2f} ГБ"
        if active and s.transition:
            text += "\n\nДля перехода на новую сеть обновите профиль по прежней ссылке в VPN-приложении. Затем в «Подключить VPN» нажмите «Проверить переход»."
        link, branded = profile_links(s.id, s.link) if active else ("", "")
        if link:
            if notice := (await recent_notices([s])).get(s.id):
                text += "\n\n" + notice
            if not s.transition:
                text += "\n\nОткройте настройки подключения, выберите Happ, INCY или v2RayTun и добавьте подписку. После импорта там же можно посмотреть устройства."
            buttons.extend(link_buttons(s.id, link))
            if branded:
                row(B(text="Страница подключения · QR", url=branded))
        if s.renew_terms:
            text += f"\nАвтопродление · до {rubles.rub(s.renew_terms['limit'])}"
            row(button("Отключить автопродление", f"renewset:{s.id}:0:{s.tid}"))
        elif (
            active
            and can_renew
            and t.prices.get("wallet")
            and await methods(d, "rub_chat")
        ):
            row(button("Включить автопродление", f"renewask:{s.id}"))
        if can_renew:
            row(button("Продлить", f"plan:{t.id}:{s.id}"))
        if (
            not t.trial
            and not s.transition
            and active
            and (s.traffic_cap or t.traffic)
            and await methods(d, "rub_chat")
        ):
            row(button("Докупить ГБ · Белые списки", f"packs:{s.id}"))
        from backend.traffic import upgrade_targets

        if await upgrade_targets(d, s, t) and "wallet" in await methods(d, "rub_chat"):
            row(button("Изменить тариф", f"upgrade:{s.id}"))
        if t.trial or (state == "expired" and not can_renew):
            row(button("Выбрать тариф", "buy"))
        if active and (link or s.transition):
            row(mini("Подключить VPN", f"connect&sid={s.id}"))
        if active and not s.transition:
            row(button("Устройства", f"devices:{s.id}"))
        row(
            button("Диагностика", f"diagnose:{s.id}"),
            button("Обновить", "sync:" + args[0]),
        )
        p = "subscriptions"
    elif p in ("devices", "unlink", "unlinkyes"):
        from backend.devices import list_devices, remove_device

        s = await owned(d, u.id, int(args[0]), True)
        stamp = now()
        days = (
            await d.scalar(select(tariffs.c.days).where(tariffs.c.id == s.tid))
            if s.status == "active" and 0 < s.end <= stamp
            else 0
        )
        require(
            subscription_state(s.status, s.end, days, stamp) != "expired",
            "Срок подписки истёк. Откройте «Мои подписки», чтобы продлить доступ или выбрать тариф.",
        )
        require(
            access_open(s.status, s.end, stamp) and not s.transition,
            "Подписка недоступна",
        )
        title = "Устройства"
        back = f"sub:{s.id}"
        if p == "unlinkyes":
            await remove_device(d, s, int(args[1]))
            text = "Устройство отключено. Подключить новое можно по той же ссылке."
            row(button("Обновить список", f"devices:{s.id}"))
        else:
            devices = await list_devices(d, s)
            if p == "unlink":
                item = next((x for x in devices if x["id"] == int(args[1])), None)
                require(item, "Устройство уже отключено")
                text = f"Отключить {item['name']}? Освободится одно место."
                back = f"devices:{s.id}"
                row(button("Подтвердить отключение", f"unlinkyes:{s.id}:{item['id']}"))
            else:
                device_notes = []
                if s.devices > 0:
                    device_notes.append(f"Занято мест · {len(devices)} из {s.devices}")
                    if len(devices) == s.devices:
                        device_notes.append(
                            "Все места по текущему лимиту заняты. Для нового устройства освободите место."
                        )
                device_notes.append(
                    "Выберите устройство для отключения."
                    if devices
                    else "После первого подключения устройство появится здесь."
                )
                text = "\n\n".join(device_notes)
                for device in devices:
                    row(button(device["name"][:48], f"unlink:{s.id}:{device['id']}"))
                row(button("Обновить список", key))
        p = "devices"
    elif p == "sync":
        s = await owned(d, u.id, int(args[0]), True)
        await refresh_status(d, u, s, await one(d, tariffs, tariffs.c.id == s.tid))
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
    elif (
        p in ("plan", "pay")
        and await rub_catalog(d)
        and (
            rub_plan := await one(
                d,
                tariffs,
                tariffs.c.id == int(args[0]),
                tariffs.c.enabled,
                ~tariffs.c.trial,
            )
        )
    ):
        require(
            rub_plan.prices.get("wallet") and "wallet" in await methods(d, "site"),
            "Тариф временно недоступен",
        )
        title = (
            rub_plan.name + " · " + period(rub_plan.days)
            if rub_plan.days
            else "Навсегда"
        )
        text = (
            details(rub_plan)
            + f"\n\nСтоимость · {price_label(rub_plan)}\nБаланс · {wallet_amount((await summary(d, u.id))['kopecks'], None)}"
        )
        renew = (int(args[1]) or None) if len(args) > 1 else None
        back = f"sub:{renew}" if renew else "buy"
        if await rubles.enabled(d):
            code = await cache.get("promo:" + str(u.id)) or ""
            try:
                v = await checkout(
                    d,
                    u.id,
                    rub_plan.id,
                    "wallet",
                    "rub_chat",
                    code,
                    renew,
                    preview=True,
                )
            except HTTPException as exc:
                if not code or "промокод" not in str(exc.detail).lower():
                    raise
                return await page(d, u, f"promo:{rub_plan.id}:{renew or 0}:error")
            total = v["amount"]
            if renew:
                title = "Продление · " + title
            text += f"\nК списанию · {rubles.rub(total)}"
            if v["extra"]:
                text += f"\nДополнительных дней · {v['extra']}"
            short = total - (await summary(d, u.id))["kopecks"]
            if short > 0:
                text += f"\nНе хватает {rubles.rub(short)}"
                if v.get("intent"):
                    row(
                        rubles.primary(
                            f"Пополнить на {v['rub']} ₽ и купить",
                            "finish:" + v["intent"],
                        )
                    )
                row(await rubles.shortfall(d, short))
            else:
                row(
                    rubles.primary(
                        f"Списать {rubles.rub(total)}" if total else "Активировать",
                        f"rubpay:{rub_plan.id}:{renew or 0}:{v['quote']}",
                    )
                )
            row(
                button(
                    "Убрать промокод" if code else "Промокод",
                    f"{'clear' if code else 'promo'}:{rub_plan.id}:{renew or 0}",
                )
            )
        available = await credits(d, u.id)
        if (
            available
            and not await cache.get("promo:" + str(u.id))
            and rub_plan.prices.get("stars")
            and "stars" in await methods(d, "mini")
        ):
            alt = await checkout(
                d,
                u.id,
                rub_plan.id,
                "prepaid",
                "mini",
                await cache.get("promo:" + str(u.id)) or "",
                renew,
                preview=True,
            )
            if 0 < alt["amount"] <= available:
                row(
                    button(
                        f"Использовать предоплату · {alt['amount']} ед.",
                        f"spend:{rub_plan.id}:{renew or 0}:{alt['quote']}",
                    )
                )
        row(button("Баланс", "balance"), button("Мои подписки", "subscriptions"))
        p = "plans"
    elif p in ("plan", "pay", "spend"):
        tid = int(args[0])
        renew = (int(args[1]) or None) if len(args) > 1 else None
        category_suffix = ":category" if p == "plan" and args[-1] == "category" else ""
        if p in ("pay", "spend"):
            require(len(args) == 3, "Выберите тариф заново")
        t = await one(d, tariffs, tariffs.c.id == tid)
        require(t, "Тариф недоступен")
        code = "" if t.trial else await cache.get("promo:" + str(u.id)) or ""
        try:
            v = await checkout(
                d,
                u.id,
                tid,
                "prepaid" if p == "spend" else "stars",
                "mini",
                code,
                renew,
                preview=p == "plan",
                quote=args[2] if p != "plan" else None,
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
        if p in ("pay", "spend"):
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
        if v["amount"]:
            available = await credits(d, u.id)
            if available >= v["amount"]:
                alt = await checkout(
                    d, u.id, tid, "prepaid", "mini", code, renew, preview=True
                )
                row(
                    button(
                        f"С баланса · {v['amount']} ед.",
                        f"spend:{tid}:{renew or 0}:{alt['quote']}",
                    )
                )
                text += f"\nБаланс SbaVPN · {available} ед."
            elif available:
                row(button(f"Пополнить · на балансе {available} ед.", "fund"))
        if renew:
            title = "Продление подписки"
            back = f"sub:{renew}"
        if code:
            text += "\n\nПромокод применён. Итог уже учитывает его условия."
        text += (
            "\n\nПри оплате звёздами подтвердите счёт в Telegram. При оплате с баланса единицы спишутся сразу."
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
    elif p in ("history", "ledger"):
        from backend.schema import wallet_entries

        offset = int(args[0]) if args else 0
        require(0 <= offset <= 100000)
        ledger = p == "ledger"
        tab = wallet_entries if ledger else orders
        q = select(tab).where(tab.c.uid == u.id)
        if not ledger:
            q = q.where((orders.c.status != "pending") | (orders.c.expires > now()))
        data = await rows(d, q.order_by(tab.c.id.desc()).offset(offset * 6).limit(7))
        title = "Движение средств" if ledger else "История заказов"
        text = "Операций пока нет." if not data else ""
        for x in data[:6]:
            if ledger:
                label = {
                    "pack": "Пакет или смена тарифа",
                    "order": "Подписка",
                    "fund": "Пополнение",
                    "sbp": "СБП, вручную",
                    "crypto": "Крипта",
                    "refund": "Возврат",
                    "pack-refund": "Возврат",
                }.get(x["ref"].split(":")[0], "Баланс")
                text += f"{date(x['created'])} · {label} · {rubles.rub(x['amount'])}\n"
            else:
                status = {
                    "issued": "Готово",
                    "paid": "Оплачено",
                    "pending": "К оплате",
                    "gift": "Подарок",
                    "credited": "Зачислено",
                    "refunded": "Возврат",
                    "cancelled": "Отмена",
                    "expired": "Истёк",
                }.get(x["status"], "Проверка")
                price = (
                    rubles.invoice_price(x["amount"], x["currency"])
                    if x["amount"]
                    else "Бесплатно"
                )
                text += f"№{x['id']} · {date(x['created'])} · {x['snapshot'].get('name', 'Пополнение')[:48]}\n"
                row(button(f"№{x['id']} · {price} · {status}", "order:" + x["ref"]))
        if offset:
            row(button("Новее", f"{p}:{offset - 1}"))
        if len(data) > 6:
            row(button("Раньше", f"{p}:{offset + 1}"))
        row(
            button("История заказов", "history")
            if ledger
            else button("Движение средств", "ledger")
        )
        back = "profile"
        p = "payment"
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
        if o.snapshot.get("recipient") and o.status != "refunded":
            return (
                "success",
                "🎁 Получатель принял подарок.",
                [[button("Мои подарки", "gift"), button("Меню", "menu")]],
            )
        if o.status == "issued" and o.issued:
            s = await owned(d, u.id, o.issued)
            if s.status == "active" and s.end > now():
                t = await one(d, tariffs, tariffs.c.id == s.tid)
                body, actions = activation(
                    s, t, o.renew, allow_traffic=bool(await methods(d, "rub_chat"))
                )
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
            "refunded": "Возврат оформлен.",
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
        if o.tid is None:
            title = f"Пополнение №{o.id}"
            if (
                o.method in rubles.NAMES
                and await rubles.enabled(d)
                and o.status == "pending"
            ):
                text = f"{rubles.NAMES[o.method]}\nНа баланс · {rubles.rub(o.snapshot['deposit'])}\nК оплате · {rubles.invoice_price(o.amount, o.currency)}\n\n"
                if o.expires <= now():
                    text += "Срок счёта истёк. Проверяем итоговый статус."
                elif o.url:
                    text += "Оплатите счёт один раз. После подтверждения кассы баланс обновится автоматически."
                    row(B(text="Оплатить счёт", url=o.url, style="primary"))
                else:
                    text += "Готовим счёт. Обновите статус через несколько секунд."
            if o.method == "stars":
                if "star_kopecks" in o.snapshot:
                    text = (
                        f"К оплате · {o.amount} ⭐\nНа баланс · {rubles.rub(o.snapshot['deposit'])}\n1 ⭐ = {rubles.rub(o.snapshot['star_kopecks'])}\n\n"
                        + text
                    )
                else:
                    text = f"{o.amount} ед. SbaVPN · {o.amount} ⭐\n\n" + text
            if o.status == "credited":
                text = "Оплата подтверждена. Средства зачислены."
                row(button("Выбрать тариф", "buy"))
            row(button("Мой баланс", "balance"))
        if o.status in ("expired", "cancelled"):
            text += "\n\nЕсли списания не было, выберите тариф заново. Если деньги списаны, сообщите поддержке номер заказа."
            row(button("Выбрать тариф", "buy"))
        row(button("Помощь с оплатой", "paysupport"))
        if o.status in ("pending", "paid"):
            row(button("Обновить статус", key))
        row(button("Подписки", "subscriptions"))
        p = {
            "issued": "active",
            "paid": "success",
            "credited": "success",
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
    elif p in ("referral", "refqr", "refstats", "reflist", "refshare"):
        title, text, buttons = await invites.screen(d, u, p, args)
        back = "profile" if p == "referral" else "referral"
        p = "referral"
    elif p in ("refpay", "refconfirm"):
        require(args and args[0] in ("sbp", "crypto"))
        method = args[0]
        label = "СБП" if method == "sbp" else "криптовалюта"
        if p == "refconfirm":
            require(len(args) == 2 and args[1].isascii() and args[1].isdigit())
            ticket = await request_payout(d, u.id, method, int(args[1]))
            text = f"Заявка №{ticket} передана в поддержку. Перевод не отправлен. Поддержка уточнит детали в обращении."
            row(mini("Открыть поддержку", "support"))
        else:
            r = await referral_info(d, u.id)
            require(
                not r["ticket"] and r["available"] >= r["minimum"],
                "Проверьте сумму и открытые заявки.",
            )
            text = f"Способ: {label}.\nСумма: {wallet_amount(r['available'], None)}.\nПодтвердите резервирование суммы и отправку заявки в поддержку. Реквизиты указывайте только в этом обращении к поддержке."
            row(button("Подтвердить заявку", f"refconfirm:{method}:{r['available']}"))
        row(button("К реферальной программе", "referral"))
        p = "referral"
    elif p in ("paysupport", "support", "help"):
        if p == "support":
            text = "Выберите тему или создайте обращение. В обращении укажите устройство, что вы пытались сделать и на каком шаге возникла ошибка.\n\nНе отправляйте коды входа и ссылки подписки."
            row(button("Подключение", "help"), button("Оплата", "paysupport"))
        elif p == "help":
            row(button("Инструкции по устройствам", "guide"))
            row(button("Диагностика подписки", "diagnose"))
            text = "Откройте инструкцию для своей системы и установите указанный клиент. В разделе «Мои подписки» скопируйте ссылку и добавьте её в клиент.\n\nЕсли соединение не устанавливается, проверьте срок подписки и обновите её данные."
            row(
                mini("Открыть в Mini App", "connect"),
                button("Мои подписки", "subscriptions"),
            )
        else:
            text = "Откройте историю платежей и проверьте статус заказа. Если деньги списаны, а доступ не появился, не оплачивайте повторно.\n\nВ обращении укажите номер заказа, сумму и время списания."
            row(button("История платежей", "history"))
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
        for k, label in [
            ("alerts", "Срок подписки"),
            ("traffic_alerts", "Остаток ГБ"),
            ("access_alerts", "Проблемы подключения"),
            ("marketing", "Рассылки"),
        ]:
            row(button(label + (" · Вкл" if u[k] else " · Выкл"), "toggle:" + k))
        row(button("Вход на сайт", "login"))
        row(mini("Пользовательское соглашение", "terms"))
        row(mini("Публичная оферта", "offer"))
        row(mini("Политика конфиденциальности", "privacy"))
    elif p == "toggle":
        require(
            args
            and args[0] in ("alerts", "traffic_alerts", "access_alerts", "marketing")
        )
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
    async with cache.lock(f"screen-lock:{u.id}", timeout=45, blocking_timeout=40):
        await render(m, u, key, editing)


async def render(m, u, key, editing):
    message_id = m.message_id if editing else None
    async with db.begin() as d:
        user = await register(
            d,
            u.id,
            u.first_name,
            u.username,
            key[10:] if key.startswith("start ref_") else "",
            campaign=key[6:] if key.startswith("start ad_") and not editing else "",
        )
        target = re.fullmatch(
            r"start (renew|packs|sub|diagnose|devices)_([1-9][0-9]{0,9})", key
        )
        open_plans = key == "start plans"
        key = "receive:" + key[11:] if key.startswith("start gift_") else key.split()[0]
        if key in ("start", "menu") and not editing:
            from backend.activity import visit

            await visit(d, user.id, "bot")
        if open_plans:
            key = "buy"
        if target:
            action, sid = target.groups()
            sub = (
                await one(d, subs, subs.c.uid == user.id, subs.c.id == int(sid))
                if int(sid) <= 2147483647
                else None
            )
            key = "subscriptions"
            if sub:
                key = (
                    f"plan:{sub.tid}:{sid}" if action == "renew" else f"{action}:{sid}"
                )
        if key == "login":
            code = await code_for(user.id)
            await m.answer(
                f"Код на 2 минуты для {env('DOMAIN')}:\n{code}\nНикому не сообщайте код.",
                protect_content=True,
                reply_markup=K(
                    inline_keyboard=[
                        [B(text="Скопировать код", copy_text=CopyTextButton(text=code))]
                    ]
                ),
            )
            return
        if key.startswith("adm:"):
            await admin_panel.render(m, user, key, d)
            return
        if key == "input":
            raw_state = await cache.get(admin_panel.STATE + str(user.id))
            if raw_state:
                await cache.delete(admin_panel.STATE + str(user.id))
                await admin_panel.handle_input(m, d, user, json.loads(raw_state))
                return
        if key != "input":
            await cache.delete("input:" + str(user.id))
        if key == "input" and (target := await cache.getdel("input:" + str(user.id))):
            if target.split(":")[0] == "customrub":
                message_id = int(await cache.getdel(f"amount-msg:{user.id}") or 0)
                try:
                    key = rubles.amount_target(
                        target, m.text, await rubles.minimum_rub(d)
                    )
                except HTTPException:
                    key = target
            elif m.text == "-":
                await cache.delete("promo:" + str(user.id))
            else:
                await cache.set("promo:" + str(user.id), m.text.strip()[:64], ex=900)
            if target.split(":")[0] != "customrub":
                key = target if target.startswith("plan:") else "buy"
        qr_link = None
        if key.startswith("subqr:"):
            require(
                re.fullmatch(r"subqr:[1-9][0-9]{0,9}", key), "Откройте подписку заново"
            )
            sid = int(key.split(":")[1])
            card = await qr_card(d, user.id, sid)
            if card:
                qr_link, text, buttons = card
            else:
                key = f"sub:{sid}"
        if not qr_link:
            section, text, buttons = await page(d, user, key)
        # Find the callback before changing its label or moving the row.
        pending = next(
            (
                b.callback_data
                for row in buttons
                for b in row
                if (b.callback_data or "").startswith(("order:", "sbpinfo:"))
                and b.text == "Обновить статус"
            ),
            None,
        )
        if not qr_link:
            text, buttons, style = await presentation.customized(
                d, section, text, buttons
            )
        if key == "refqr":
            qr_link = invites.invitation(user)
        if not qr_link:
            asset, photo_hash, upload = presentation.photo_choice(section, style)
            file = root / (asset or (await manifest(d))[section])
    if qr_link:
        photos = [await asyncio.to_thread(invites.qr_image, qr_link)]
    else:
        ck = (
            f"photo:{m.bot.id}:editor:{photo_hash}"
            if upload
            else f"photo:{m.bot.id}:{file.name}:{file.stat().st_mtime_ns}"
        )
        cached = await cache.get(ck)
        photos = ([cached] if cached else []) + [upload or FSInputFile(file)]
    mode = "HTML"

    async def send(rows, custom):
        kb = K(inline_keyboard=rows)
        caption = text if custom else re.sub(r"</?tg-emoji[^>]*>", "", text)
        for photo in photos:
            try:
                if message_id:
                    return await m.bot.edit_message_media(
                        media=InputMediaPhoto(
                            media=photo, caption=caption, parse_mode=mode
                        ),
                        chat_id=m.chat.id,
                        message_id=message_id,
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
                    if key.startswith("subqr:"):
                        raise HTTPException(
                            409,
                            "Откройте «Мои подписки» и нажмите «Мой QR-код» ещё раз.",
                        ) from None
                    return await m.answer_photo(
                        photo, caption=caption, parse_mode=mode, reply_markup=kb
                    )
                if isinstance(photo, str) and (
                    "file" in error or "identifier" in error
                ):
                    continue
                raise

    r = await icons.with_icons(buttons, send, caption=text)
    if isinstance(r, Message):
        message_id = r.message_id
    if key.split(":")[0] == "customrub" and message_id:
        await cache.set(f"amount-msg:{user.id}", message_id, ex=180)
    if pending and message_id:
        await cache.set(f"screen:{user.id}", f"{message_id}|{pending}", ex=86400)
    else:
        await cache.delete(f"screen:{user.id}")
    if not qr_link and isinstance(r, Message) and r.photo:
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
    days = 1 if q.data == "report:open" else next((k for k in PERIODS if q.data == f"report:{k}"), None)
    if days is None:
        return await q.answer("Неизвестный период")
    await q.answer("Обновляю статистику")
    await show_admin(q.message, q.from_user.id, days, editing=q.data != "report:open")


@dp.callback_query()
async def click(q: CallbackQuery):
    await q.answer()
    if isinstance(q.message, Message):
        await route(q.message, q.from_user, q.data or "menu", True)


VERSION = "0.9.17"


def is_admin(m):
    return m.chat.type == "private" and str(m.from_user.id) in env(
        "ADMIN_IDS", ""
    ).replace(" ", "").split(",")


async def bot_owner(d, m):
    if not is_admin(m):
        return None
    return await d.scalar(
        select(users.c.id)
        .join(admins, admins.c.uid == users.c.id)
        .join(roles, roles.c.id == admins.c.role_id)
        .where(
            users.c.tg == m.from_user.id,
            ~users.c.blocked,
            admins.c.enabled,
            roles.c.role == "owner",
        )
    )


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
    async with db.begin() as d:
        actor = await bot_owner(d, m)
        if not actor:
            return
        user = await one(d, users, users.c.id == actor)
        await admin_panel.render(m, user, "adm:home", d)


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
    async with db.begin() as d:
        actor = await bot_owner(d, m)
        if not actor:
            return
        await add(d, audit, uid=actor, action="bot_version")
    await m.answer(
        f"SbaVPN {VERSION} · Загружено иконок: {len(icons.ids)}/{len(icons.files)}"
    )


@dp.message(Command("icons"))
async def publish_icons(m: Message):
    if m.chat.type != "private":
        return
    async with db.begin() as d:
        actor = await bot_owner(d, m)
        if not actor:
            return
        await add(d, audit, uid=actor, action="bot_icons")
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


@dp.message(Command("payments"))
async def payment_options(m: Message):
    async with db.begin() as d:
        actor = await bot_owner(d, m)
        if not actor:
            return
        await add(d, audit, uid=actor, action="bot_payments")
        text = await rubles.diagnostics(d)
    await m.answer(text, protect_content=True)


@dp.message(Command("bill"))
async def issue_manual(m: Message):
    async with db.begin() as d:
        actor = await bot_owner(d, m)
        if not actor:
            return
        await add(d, audit, uid=actor, action="bot_bill_redirect")
    await m.answer(
        "Откройте «Заявки СБП и крипта» в админке. Выдача счёта требует нового кода 2FA.",
        protect_content=True,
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
                    "Не удалось настроить кнопку Mini App. Приложение доступно в главном меню.",
                    flush=True,
                )
        await dp.start_polling(bot, handle_as_tasks=False)


if __name__ == "__main__":
    asyncio.run(main())
