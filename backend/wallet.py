import json
from datetime import datetime
from decimal import ROUND_HALF_UP, Decimal
from uuid import uuid4
from xml.etree import ElementTree

import httpx
from sqlalchemy import func, select
from sqlalchemy import text as sql_text

from .core import add, cache, count, edit, env, notify, now, one, require, setting
from .schema import admins, roles, topups, users, wallet_entries

CBR = "https://www.cbr.ru/scripts/XML_daily.asp"


def parse_rate(raw):
    root = ElementTree.fromstring(raw)
    usd = root.find("./Valute[CharCode='USD']")
    rate = Decimal(usd.findtext("Value").replace(",", ".")) / Decimal(
        usd.findtext("Nominal")
    )
    if not rate.is_finite() or not 0 < rate < 10000:
        raise ValueError()
    return dict(
        rate=str(rate),
        date=datetime.strptime(root.attrib["Date"], "%d.%m.%Y").date().isoformat(),
        updated=now(),
    )


async def refresh_ton():
    async with httpx.AsyncClient(timeout=8) as client:
        r = await client.get(
            "https://api.coingecko.com/api/v3/simple/price",
            params={
                "ids": "the-open-network",
                "vs_currencies": "usd",
                "include_last_updated_at": "true",
            },
        )
        r.raise_for_status()
        data = json.loads(r.content, parse_float=Decimal)["the-open-network"]
        usd = Decimal(data["usd"])
        require(0 < usd < 100000 and abs(now() - data["last_updated_at"]) < 1800)
        await cache.set("ton:per-usd", str(Decimal(1) / usd), ex=900)


async def refresh_rate():
    async with httpx.AsyncClient(timeout=8) as client:
        try:
            r = await client.get(CBR)
            r.raise_for_status()
            value = parse_rate(r.content)
        except (
            httpx.HTTPError,
            ElementTree.ParseError,
            ValueError,
            TypeError,
            AttributeError,
            ArithmeticError,
        ):
            r = await client.get("https://www.cbr-xml-daily.ru/daily_json.js")
            r.raise_for_status()
            data = json.loads(r.content, parse_float=Decimal)
            usd = data["Valute"]["USD"]
            stamp = datetime.fromisoformat(data["Date"])
            require(abs(now() - stamp.timestamp()) < 7 * 86400)
            rate = Decimal(usd["Value"]) / usd["Nominal"]
            require(0 < rate < 10000)
            value = dict(
                rate=str(rate),
                date=stamp.date().isoformat(),
                updated=now(),
                source="cbr-xml-daily.ru",
            )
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


async def current_rate():
    """Only use a verified, current quote. RUB and XTR do not require one."""
    try:
        fx = json.loads(await cache.get("usd:rub") or "null")
        if not isinstance(fx, dict) or type(fx.get("updated")) is not int:
            return None
        if not 0 <= now() - fx["updated"] < 86400:
            return None
        value = fx.get("rate")
        if type(value) not in (str, int):
            return None
        rate = Decimal(value)
        if rate.is_finite() and Decimal("0.0001") <= rate < 10000:
            return dict(fx, rate=str(rate), date=str(fx.get("date", "")))
    except (ValueError, ArithmeticError, TypeError):
        pass
    return None


async def summary(d, uid):
    n = await balance(d, uid)
    fx = await current_rate()
    return dict(minimum=await minimum_rub(d), kopecks=n, fx=fx, text=display(n, fx))


async def debit(d, uid, n, ref):
    # Checkout/traffic purchase already holds the user's row FOR UPDATE.
    require(type(n) is int and n > 0)
    key = "order:" + ref
    previous = await one(d, wallet_entries, wallet_entries.c.ref == key)
    if previous:
        require(
            previous.uid == uid and previous.amount == -n,
            "Списание уже учтено с другими условиями",
            409,
        )
        return
    require(
        await balance(d, uid) >= n,
        "Недостаточно средств. Пополните баланс в профиле.",
        409,
    )
    await add(d, wallet_entries, uid=uid, amount=-n, ref=key)


async def request_topup(d, uid, n, method="sbp", intent=""):
    from .automatic import bind, binding

    user = await one(d, users, users.c.id == uid, lock=True)
    require(user and not user.blocked)
    prefix = "crypto:" if method == "crypto" else "sbp:"
    old = await binding(d, uid, intent)
    if old:
        require(
            old.source.startswith(prefix), "Для этого заказа уже выставлен счёт", 409
        )
        req = await one(
            d, topups, topups.c.uid == uid, topups.c.ref == old.source[len(prefix) :]
        )
        require(
            req and req.method == method and req.amount == n,
            "Для этого заказа уже выставлен счёт с другими условиями",
            409,
        )
        return req.id
    minimum = await minimum_rub(d)
    require(minimum * 100 <= n <= 10000000, f"Сумма от {minimum} до 100 000 ₽")
    owners = await operators(d, uid)
    if method == "sbp_link":
        require(owners, "Нет доступного администратора для СБП", 503)
    elif method == "crypto":
        require(
            owners and (await setting(d, "funding")).get("manual_crypto", True),
            "Сейчас нет доступного администратора",
            503,
        )
    else:
        require(method == "sbp" and env("SBP_INSTRUCTIONS"), "СБП пока недоступна", 503)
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
    ref = uuid4().hex
    await bind(d, uid, intent, prefix + ref, n)
    i = await add(
        d, topups, uid=uid, amount=n, ref=ref, status="pending", method=method
    )
    label = "Крипта" if method == "crypto" else "СБП"
    for a in owners:
        prompt = (
            f"{label} · заявка №{i} · {display(n, None)} · пользователь #{uid}. Для выдачи отправьте команду с настоящей ссылкой на счёт\n/bill {i} HTTPS_ССЫЛКА"
            if method in ("crypto", "sbp_link")
            else f"Заявка СБП №{i} · {display(n, None)} · пользователь #{uid}. Проверьте выписку в банке."
        )
        await notify(d, a, f"{method}:{i}:{a}", prompt)
    return i


async def cancel_request(d, uid, i):
    t = await one(d, topups, topups.c.id == i, topups.c.uid == uid, lock=True)
    require(t and t.status == "pending", "Заявка уже закрыта", 409)
    await edit(
        d,
        topups,
        i,
        status="cancelled",
        reviewed=now(),
        comment="Отменено пользователем",
    )
    for a in await operators(d, uid):
        await notify(
            d,
            a,
            f"cancel-topup:{i}:{a}",
            f"Клиент отменил заявку №{i}. Проверьте выписку перед закрытием внешнего счёта.",
        )


async def review(d, reviewer, i, approve, reference, comment):
    t = await one(d, topups, topups.c.id == i, lock=True)
    require(t and t.status == "pending", "Заявка уже обработана или отсутствует", 409)
    require(t.uid != reviewer, "Свои заявки подтверждать нельзя", 403)
    reference = reference.strip().upper()
    if approve:
        require(t.method == "sbp" or t.invoice, "Сначала выдайте счёт")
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
        kind = "crypto" if t.method == "crypto" else "sbp"
        await credit_topup(d, t.uid, t.amount, kind + ":" + t.ref)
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
        d,
        t.uid,
        f"sbp-result:{i}",
        f"Заявка {'СБП' if t.method != 'crypto' else 'Крипта'} №{i}. {text}. {comment[:200]}",
    )
    return {"status": status}


async def minimum_rub(d):
    return (await setting(d, "funding")).get("minimum_rub", 10)


async def credit_topup(d, uid, amount, ref):
    """Only for verified external deposits. Serialize the first deposit across providers."""
    from .schema import fund_rewards, refs

    require(type(amount) is int and amount > 0)
    user = await one(d, users, users.c.id == uid, lock=True)
    require(user)
    existing = await one(d, wallet_entries, wallet_entries.c.ref == ref)
    if existing:
        require(
            existing.uid == uid and existing.amount == amount,
            "Пополнение уже учтено с другими условиями",
            409,
        )
        return
    from .operations import emit

    await emit(d, uid, "deposit:" + ref, "Пополнение · " + display(amount, None))
    source = await add(d, wallet_entries, uid=uid, amount=amount, ref=ref)
    from .automatic import credited

    await credited(d, uid, ref)
    cfg = await setting(d, "referral")
    if not cfg.get("on_deposit") or user.blocked:
        return
    r = await one(d, refs, refs.c.uid == uid)
    if not r or r.parent == uid:
        return
    parent = await one(d, users, users.c.id == r.parent, lock=True)
    if parent.blocked or (
        cfg.get("limit")
        and await count(d, fund_rewards, fund_rewards.c.uid == parent.id)
        >= cfg["limit"]
    ):
        return
    first = amount >= 100 * cfg.get("threshold_rub", 120) and not await count(
        d,
        wallet_entries,
        wallet_entries.c.uid == uid,
        wallet_entries.c.id < source,
        (
            wallet_entries.c.ref.like("crypto:%")
            | wallet_entries.c.ref.like("sbp:%")
            | wallet_entries.c.ref.like("fund:%")
        ),
    )
    welcome = 100 * cfg.get("welcome_rub", 5) if first else 0
    bonus = 100 * cfg.get("inviter_rub", 10) if first else 0
    share = amount * cfg.get("deposit_percent", 20) // 100
    if welcome:
        await add(d, wallet_entries, uid=uid, amount=welcome, ref=f"welcome:{uid}")
        await notify(
            d,
            uid,
            f"welcome:{uid}",
            f"Зачислено за первое пополнение · {display(welcome, None)}",
        )
    if bonus + share:
        days = cfg.get("hold", 0)
        await add(
            d,
            fund_rewards,
            uid=r.parent,
            source=source,
            commission=share,
            first_bonus=bonus,
            release=now() + days * 86400,
        )
        await notify(
            d,
            r.parent,
            f"deposit-reward:{source}",
            f"Доход за пополнение друга · {display(share + bonus, None)}. Удержание · {days} дн.",
        )


async def operators(d, uid):
    return list(
        await d.scalars(
            select(admins.c.uid)
            .join(roles)
            .join(users, users.c.id == admins.c.uid)
            .where(
                admins.c.enabled,
                roles.c.role == "owner",
                ~users.c.blocked,
                users.c.id != uid,
            )
        )
    )


async def issue_invoice(d, reviewer, i, url):
    from .connect import https_url
    from .core import seal
    from .schema import audit

    t = await one(d, topups, topups.c.id == i, lock=True)
    require(
        t
        and t.method in ("crypto", "sbp_link")
        and t.status == "pending"
        and not t.invoice,
        "Нет ожидающей заявки или счёт уже выдан",
    )
    require(reviewer in await operators(d, t.uid), "Нет прав на выдачу", 403)
    require(
        isinstance(url, str) and len(url) <= 1024 and https_url(url),
        "Нужна HTTPS-ссылка на счёт",
    )
    await edit(d, topups, i, invoice=seal(url))
    await add(
        d,
        audit,
        uid=reviewer,
        action="issue_crypto" if t.method == "crypto" else "issue_sbp",
        target=str(i),
    )
    await notify(
        d,
        t.uid,
        f"manual-ready:{i}",
        f"Счёт по заявке №{i} готов. Перед оплатой проверьте сумму и получателя.",
    )
