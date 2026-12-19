"""Private QR cards and user-initiated, read-only provider checks."""

import re

from aiogram.types import InlineKeyboardButton as B
from fastapi import HTTPException
from sqlalchemy import select

from backend.access import access_open, deadline, renewable, subscription_state
from backend.connect import profile_links
from backend.core import cache, now, one, require, rows
from backend.devices import list_devices
from backend.diagnostics import refresh_status
from backend.integrations.hexpartners import ProviderError
from backend.sales import methods, owned
from backend.schema import subs, tariffs
from bot import icons
from bot.storefront import link_buttons, traffic


def button(text, key):
    return B(text=text, callback_data=key)


async def qr_card(d, uid, sid):
    sub = await owned(d, uid, sid)
    if not access_open(sub.status, sub.end, now()):
        return None
    address, _ = profile_links(sid, sub.link)
    if not address or len(address.encode()) > 1024:
        return None
    # The payload is only handed to the in-process QR encoder. Never put it in
    # captions, file names, callbacks, external QR services or shared photo caches.
    return (
        address,
        f"{icons.glyph('layers')} <b>Мой QR-код · №{sid}</b>\n\n"
        "На другом устройстве откройте VPN-приложение и выберите сканирование QR-кода. "
        "Наведите камеру на этот код.\n\n"
        "Код даёт доступ к вашей подписке. Не пересылайте его. После подключения нажмите «Скрыть код».",
        [
            [button("Скрыть код", f"sub:{sid}")],
            [button("Устройства", f"devices:{sid}")]
            if not sub.transition
            else [button("Проверить переход", f"sub:{sid}")],
            [button("Главное меню", "menu")],
        ],
    )


async def diagnose(d, user, sid):
    # The subscription row serializes this mirror update with renewals and removals.
    sub = await owned(d, user.id, sid, True)
    plan = await one(d, tariffs, tariffs.c.id == sub.tid)
    title = f"{plan.name} · №{sid}"
    retry = [[button("Проверить ещё раз", f"diagnose:{sid}")]]
    if not await cache.set(f"diagnose:{user.id}:{sid}", "1", nx=True, ex=15):
        return title + "\n\nСледующая проверка будет доступна через 15 секунд.", retry
    try:
        info, sub = await refresh_status(d, user, sub, plan)
    except ProviderError as exc:
        return (
            title + "\n\nНе удалось подтвердить статус подписки. " + exc.public,
            retry,
        )
    stamp = now()
    state = subscription_state(sub.status, sub.end, plan.days, stamp)
    lines = [title]
    actions = []
    if not access_open(sub.status, sub.end, stamp):
        if state == "expired":
            lines.append("Подписка неактивна. Срок действия истёк.")
            if renewable(sub.status, sub.end, plan, sub.transition):
                actions.append([button("Продлить", f"plan:{plan.id}:{sid}")])
            else:
                actions.append([button("Выбрать тариф", "buy")])
        elif state == "frozen":
            lines.append(
                "Подписка приостановлена. Обратитесь в поддержку для восстановления доступа."
            )
        else:
            lines.append(
                "Доступ пока не подтверждён. Попробуйте проверить подписку позже."
            )
    elif sub.transition:
        lines.append(
            "Идёт переход на новую сеть. Обновите профиль в VPN-приложении и проверьте переход в настройках подключения."
        )
    else:
        lines.append(
            "Активна до " + deadline(sub.end)
            if plan.days
            else "Активна · без срока окончания"
        )
        if not profile_links(sid, sub.link)[0]:
            lines.append("Ссылка подключения недоступна. Обратитесь в поддержку.")
        if sub.traffic_cap:
            cap = traffic(sub.traffic_cap)
            if info.get("traffic_used_bytes") is None:
                lines.append(f"Белые списки · лимит {cap}, остаток неизвестен")
            else:
                left = max(0, sub.traffic_cap - sub.used)
                lines.append(
                    f"Белые списки · осталось {traffic(left) if left else '0 ГБ'} из {cap}"
                )
                if not left:
                    lines.append(
                        "Пакет белых списков закончился. Попробуйте обычный сервер."
                    )
                    if not plan.trial and "wallet" in await methods(d, "rub_chat"):
                        actions.append([button("Докупить ГБ", f"packs:{sid}")])
        try:
            count = len(await list_devices(d, sub))
        except (HTTPException, ProviderError):
            lines.append("Не удалось проверить устройства. Обновите список позже.")
        else:
            if sub.devices and count <= sub.devices:
                lines.append(f"Устройства · {count} из {sub.devices}")
                if count == sub.devices:
                    lines.append(
                        "Лимит устройств исчерпан. Чтобы добавить новое устройство, отключите старое."
                    )
                elif not count:
                    lines.append(
                        "Устройств пока нет. Импортируйте ссылку в VPN-приложение."
                    )
                else:
                    lines.append(
                        "Есть свободные места. Обновите профиль в VPN-приложении."
                    )
            else:
                lines.append(
                    f"Подключено устройств · {count}. Свободные места не подтверждены."
                )
            if count:
                actions.insert(0, [button("Устройства", f"devices:{sid}")])
    return "\n".join(lines), actions + retry


PLAY = "https://play.google.com/store/apps/details?id=com.happproxy"
DESKTOP = "https://github.com/Happ-proxy/happ-desktop#readme"
GUIDES = {
    "android": (
        "Android",
        PLAY,
        (
            "Установите Happ из Google Play.",
            "Скопируйте ссылку. В Happ нажмите «+» и добавьте подписку из буфера обмена.",
            "Выберите сервер и разрешите создание VPN-подключения.",
        ),
    ),
    "ios": (
        "iOS",
        "https://happ.info/ru/",
        (
            "На сайте Happ откройте ссылку на App Store и установите приложение.",
            "Скопируйте ссылку подписки. В Happ нажмите «+» и разрешите вставку из буфера обмена.",
            "Выберите сервер. При первом подключении подтвердите добавление конфигурации VPN.",
        ),
    ),
    "windows": (
        "Windows",
        DESKTOP,
        (
            "Установите Happ для Windows. Выберите сборку x64 или ARM64 для своего компьютера.",
            "На компьютере откройте бот, скопируйте ссылку и добавьте её в Happ из буфера обмена.",
            "Обновите список серверов, выберите сервер и подключитесь.",
        ),
    ),
    "mac": (
        "macOS",
        DESKTOP,
        (
            "Установите Happ для macOS из App Store или откройте установочный файл DMG.",
            "Скопируйте ссылку на Mac. В Happ добавьте подписку из буфера обмена.",
            "Выберите сервер и подтвердите сетевые разрешения в macOS.",
        ),
    ),
    "linux": (
        "Linux",
        DESKTOP,
        (
            "Скачайте пакет Happ для вашего дистрибутива и архитектуры процессора.",
            "Запустите приложение в графическом сеансе. Скопируйте ссылку и импортируйте её из буфера обмена.",
            "Обновите список серверов, выберите сервер и подключитесь.",
        ),
    ),
    "tv": (
        "Android TV",
        PLAY,
        (
            "Установите Happ на телевизор и телефон. Подключите их к одной локальной сети.",
            "На телефоне добавьте подписку в Happ из буфера обмена.",
            "Откройте передачу подписки в Happ на телевизоре. В мобильном Happ отсканируйте код с экрана ТВ и подтвердите передачу. QR подписки в боте для сопряжения не подходит.",
        ),
    ),
}


async def guide(d, uid, args):
    require(
        len(args) <= 2 and (not args or re.fullmatch(r"0|[1-9][0-9]{0,9}", args[0])),
        "Откройте инструкцию заново",
    )
    sid = int(args[0]) if args else 0
    sub = await owned(d, uid, sid) if sid else None
    back = f"sub:{sid}" if sid else "help"
    if len(args) < 2:
        choices = [
            button(name, f"guide:{sid}:{code}") for code, (name, _, _) in GUIDES.items()
        ]
        return (
            "Подключить VPN",
            "На каком устройстве вы хотите настроить Happ?",
            [choices[i : i + 2] for i in range(0, len(choices), 2)],
            back,
        )
    code = args[1]
    require(code in GUIDES, "Выберите устройство")
    platform, url, steps = GUIDES[code]
    title = f"Happ · {platform}"
    if not sid:
        available = await rows(
            d,
            select(subs, tariffs.c.name)
            .join(tariffs)
            .where(
                subs.c.uid == uid,
                subs.c.status == "active",
                subs.c.end > now(),
                subs.c.link != "",
            )
            .order_by(subs.c.id.desc())
            .limit(30),
        )
        if len(available) > 1:
            return (
                title,
                "Выберите подписку для подключения.",
                [
                    [
                        button(
                            f"{s['name'][:35]} · №{s['id']}", f"guide:{s['id']}:{code}"
                        )
                    ]
                    for s in available
                ],
                "guide",
            )
        if available:
            sid = available[0]["id"]
            sub = await owned(d, uid, sid)
    text = "\n\n".join(f"{i}. {step}" for i, step in enumerate(steps, 1))
    buttons = [[B(text="Установить Happ", url=url)]]
    if sub and access_open(sub.status, sub.end, now()):
        link, _ = profile_links(sid, sub.link)
        text = f"Подписка №{sid}\n\n" + text
        if link:
            buttons.extend(
                link_buttons(sid, link, include_guide=False, allow_qr=code != "tv")
            )
        else:
            text += "\n\nСсылка пока недоступна. Проверьте подписку."
        buttons.append([button("Проверить подключение", f"diagnose:{sid}")])
    elif sub:
        text = (
            "Сейчас подписка неактивна. Проверьте её статус перед подключением.\n\n"
            + text
        )
        buttons.append([button("Моя подписка", f"sub:{sid}")])
    else:
        text = "Для импорта понадобится активная подписка.\n\n" + text
        buttons.append([button("Выбрать тариф", "buy")])
    return title, text, buttons, f"guide:{sid}" if args[0] != "0" else "guide"
