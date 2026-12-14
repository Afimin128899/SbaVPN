from io import BytesIO
from urllib.parse import urlencode

import qrcode
from aiogram.types import BufferedInputFile, CopyTextButton
from aiogram.types import InlineKeyboardButton as B

from backend.core import env, require, rows
from backend.referrals import audience, referral_info, statistics
from bot.rubles import companion as btn
from bot.rubles import rub


def invitation(u):
    return f"https://t.me/{env('BOT_USERNAME')}?start=ref_{u.invite}"


def qr_image(link):
    buf = BytesIO()
    qrcode.make(link, box_size=12, border=4).save(buf, format="PNG")
    return BufferedInputFile(buf.getvalue(), filename="SbaVPN.png")


async def screen(d, u, p, args):
    link = invitation(u)
    buttons = []
    title = "Реферальная программа"
    if p == "refshare":
        title = "Приглашение"
        text = f"Подключайтесь к SbaVPN по моей ссылке\n{link}"
        buttons.append(
            [
                B(
                    text="Отправить другу",
                    url="https://t.me/share/url?"
                    + urlencode({"url": link, "text": "Приглашаю в SbaVPN"}),
                )
            ]
        )
        buttons.append(
            [B(text="Скопировать ссылку", copy_text=CopyTextButton(text=link))]
        )
    elif p == "refqr":
        title = "QR-код приглашения"
        text = (
            "Покажите код другу. Для регистрации нужно открыть бота и нажать «Старт»."
        )
    elif p == "reflist":
        title = "Список рефералов"
        index = int(args[0]) if args else 0
        require(0 <= index <= 100000)
        q = audience(u.id)
        records = await rows(
            d, q.order_by(q.selected_columns.id.desc()).offset(index * 8).limit(9)
        )
        text = (
            "\n".join(
                f"№{x['id']} · {'пополнил' if x['funded'] else 'без пополнения'} · {'активен' if x['active'] else 'без подписки'}"
                for x in records[:8]
            )
            or "Пока нет приглашённых пользователей."
        )
        if index or len(records) > 8:
            buttons.append(
                ([btn("Назад", f"reflist:{index - 1}")] if index else [])
                + ([btn("Далее", f"reflist:{index + 1}")] if len(records) > 8 else [])
            )
    else:
        r = await referral_info(d, u.id)
        s = await statistics(d, u.id)
        text = f"Ваша статистика\n· Приглашено пользователей · {s['invited']}\n· Сделали первое пополнение · {s['funded']}\n· Активных рефералов · {s['active']}\n· Конверсия в пополнение · {s['conversion']}%\n· Заработано всего · {rub(s['total'])}\n· За 30 дней · {rub(s['month'])}"
        if p == "refstats":
            title = "Аналитика"
            text += "\n\nАктивные рефералы — друзья с действующей подпиской. Конверсия показывает долю приглашённых, пополнивших баланс."
        else:
            text += "\n\nКак работают награды"
            if r["on_deposit"]:
                text += f"\n· Первое пополнение от {r['threshold']} ₽ даёт другу {r['welcome']} ₽, вам {r['inviter']} ₽\n· С каждого пополнения · {r['deposit_percent']}%"
            if r["percent"] and r["currency"]:
                text += f"\n· С подходящих покупок в {r['currency']} · {r['percent']}%"
            elif not r["on_deposit"]:
                text += "\nПроцент пока не настроен."
            if r["limit"]:
                text += f"\n· Лимит начислений · {r['limit']}"
            text += f"\n\nСсылка на бота\n{link}\nВаш код · ref_{u.invite}"
            buttons.extend(
                [
                    [btn(label, k)]
                    for label, k in (
                        ("Создать приглашение", "refshare"),
                        ("Показать QR-код", "refqr"),
                        ("Список рефералов", "reflist"),
                        ("Аналитика", "refstats"),
                    )
                ]
            )
        text += f"\n\nДоходы по типам\n· Пополнения · {rub(s['commissions'])}\n· Первые пополнения · {rub(s['bonuses'])}\n· Покупки · {rub(s['purchases'])}\n\nДоступно к выводу · {rub(r['available'])}\nНа удержании · {rub(r['pending'])} ({r['hold']} дн.)\nВывод от {r['minimum'] // 100} ₽"
        if r["ticket"]:
            text += f"\nЗаявка №{r['ticket']} уже на проверке."
            buttons.append([btn("Поддержка", "support")])
        elif r["available"] >= r["minimum"]:
            buttons.append(
                [
                    btn("Вывести через СБП", "refpay:sbp"),
                    btn("Вывести криптой", "refpay:crypto"),
                ]
            )
    return title, text, buttons
