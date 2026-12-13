import json
from datetime import datetime
from decimal import ROUND_HALF_UP, Decimal
from uuid import uuid4
from xml.etree import ElementTree

import httpx
from sqlalchemy import func, select
from sqlalchemy import text as sql_text

from .core import add, cache, count, edit, env, notify, now, one, require
from .schema import admins, roles, topups, users, wallet_entries

CBR = "https://www.cbr.ru/scripts/XML_daily.asp"


def parse_rate(raw):
    root = ElementTree.fromstring(raw)
    usd = root.find("./Valute[CharCode='USD']")
    rate = Decimal(usd.findtext("Value").replace(",", ".")) / Decimal(
        usd.findtext("Nominal")
    )
    if not rate.is_finite() or rate <= 0:
        raise ValueError()
    return dict(
        rate=str(rate),
        date=datetime.strptime(root.attrib["Date"], "%d.%m.%Y").date().isoformat(),
        updated=now(),
    )


async def refresh_rate():
    async with httpx.AsyncClient(timeout=8) as client:
        r = await client.get(CBR)
        r.raise_for_status()
        value = parse_rate(r.content)
        await cache.set("usd:rub", json.dumps(value), ex=86400)


async def balance(d, uid):
    return int(
        await d.scalar(
            select(func.coalesce(func.sum(wallet_entries.c.amount), 0)).where(
                wallet_entries.c.uid == uid
            )
        )
    )


def display(n, fx):
    rub = Decimal(n) / 100
    text = f"{rub:.2f} ₽"
    if fx:
        dollars = (rub / Decimal(fx["rate"])).quantize(
            Decimal("0.01"), rounding=ROUND_HALF_UP
        )
        text += f" (≈ {dollars:.2f} $)"
    return text


async def summary(d, uid):
    n = await balance(d, uid)
    fx = json.loads(await cache.get("usd:rub") or "null")
    return dict(kopecks=n, fx=fx, text=display(n, fx))


async def debit(d, uid, n, ref):
    # checkout already holds the user's row FOR UPDATE.
    require(
        await balance(d, uid) >= n,
        "Недостаточно средств. Пополните баланс в профиле.",
        409,
    )
    await add(d, wallet_entries, uid=uid, amount=-n, ref="order:" + ref)


async def request_topup(d, uid, n):
    require(env("SBP_INSTRUCTIONS"), "СБП пока недоступна", 503)
    await one(d, users, users.c.id == uid, lock=True)
    require(
        not await count(d, topups, topups.c.uid == uid, topups.c.status == "pending"),
        "Дождитесь проверки текущей заявки",
        409,
    )
    require(
        await count(d, topups, topups.c.uid == uid, topups.c.created > now() - 86400)
        < 10,
        "Достигнут суточный лимит заявок",
        429,
    )
    i = await add(d, topups, uid=uid, amount=n, ref=uuid4().hex, status="pending")
    q = (
        select(admins.c.uid)
        .join(roles)
        .where(admins.c.enabled, roles.c.role == "owner")
    )
    for a in await d.scalars(q):
        await notify(
            d,
            a,
            f"sbp:{i}:{a}",
            f"Заявка СБП №{i} · {display(n, None)} · пользователь #{uid}. Проверьте выписку в банке.",
        )
    return i


async def review(d, reviewer, i, approve, reference, comment):
    t = await one(d, topups, topups.c.id == i, lock=True)
    require(t and t.status == "pending", "Заявка уже обработана или отсутствует", 409)
    require(t.uid != reviewer, "Свои заявки подтверждать нельзя", 403)
    reference = reference.strip().upper()
    if approve:
        require(4 <= len(reference) <= 100, "Укажите номер операции из выписки")
        await one(d, users, users.c.id == t.uid, lock=True)
        await d.execute(
            sql_text("SELECT pg_advisory_xact_lock(hashtextextended(:reference, 1))"),
            {"reference": reference},
        )
        require(
            not await count(d, topups, topups.c.bank_ref == reference),
            "Этот перевод уже учтён",
            409,
        )
        await add(d, wallet_entries, uid=t.uid, amount=t.amount, ref="sbp:" + t.ref)
    status = "approved" if approve else "rejected"
    await edit(
        d,
        topups,
        i,
        status=status,
        reviewer=reviewer,
        reviewed=now(),
        bank_ref=reference if approve else None,
        comment=comment[:200],
    )
    text = "Зачислено " + display(t.amount, None) if approve else "Отклонено"
    await notify(
        d, t.uid, f"sbp-result:{i}", f"Заявка СБП №{i}. {text}. {comment[:200]}"
    )
    return {"status": status}
