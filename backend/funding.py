"""Prepaid VPN service units bought with Stars, and independent RUB site funding."""

import hmac
from decimal import ROUND_CEILING, Decimal
from uuid import UUID, uuid4

from sqlalchemy import case, func, select

from .core import add, cache, count, digest, enqueue, env, now, one, require
from .integrations.payments import currencies, units
from .schema import events, orders, tariffs, users
from .wallet import current_rate

STAR_KOPECKS = 130
PACKS = (50, 100, 250, 500, 1000, 2500)


async def credits(d, uid):
    delta = case(
        (
            (orders.c.status == "credited")
            & orders.c.snapshot["star_kopecks"].as_integer().is_(None),
            orders.c.amount,
        ),
        (orders.c.method == "prepaid", -orders.c.amount),
        else_=0,
    )
    return int(
        await d.scalar(
            select(func.coalesce(func.sum(delta), 0)).where(
                orders.c.uid == uid,
                orders.c.currency == "XTR",
                orders.c.status.in_(["credited", "paid", "issued"]),
            )
        )
    )


def conversion(m):
    if m == "lave":
        return Decimal(1)
    if m not in ("usdt", "xrocket", "ton"):
        return None
    try:
        n = Decimal(env("TOPUP_" + currencies[m] + "_PER_USD", ""))
        if n.is_finite() and Decimal("0.000001") <= n <= 1000:
            return n
    except ArithmeticError:
        pass
    return None


async def stars_available(d):
    from .sales import methods

    return (
        "stars" in await methods(d, "mini")
        and "wallet" in await methods(d, "site")
        and bool(
            await d.scalar(
                select(tariffs.c.id)
                .where(
                    tariffs.c.enabled,
                    ~tariffs.c.trial,
                    tariffs.c.prices["wallet"].as_integer() > 0,
                )
                .limit(1)
            )
        )
    )


async def coefficient(method):
    if method == "ton":
        live = await cache.get("ton:per-usd")
        if live:
            try:
                n = Decimal(live)
                if n.is_finite() and Decimal("0.000001") <= n <= 1000:
                    return n
            except ArithmeticError:
                pass
        if env("TON_LIVE_ONLY") == "1":
            return None
    return conversion(method)


async def funding_options(d):
    from .sales import methods

    enabled = await methods(d, "site")
    fx = await current_rate()
    if not fx or "wallet" not in enabled:
        return []
    return [m for m in enabled if await coefficient(m)]


async def funding(d, uid, method, value, *, bot=False, quote="", chat=False, intent=""):
    from .automatic import bind, binding
    from .sales import methods
    from .wallet import minimum_rub

    user = await one(d, users, users.c.id == uid, lock=True)
    require(user and not user.blocked)
    old = await binding(d, uid, intent) if bot or quote else None
    if old:
        require(
            old.source.startswith("fund:"), "Для этого заказа уже выставлен счёт", 409
        )
        o = await one(d, orders, orders.c.uid == uid, orders.c.ref == old.source[5:])
        require(
            o
            and o.method == method
            and value == (o.amount if bot else o.snapshot["deposit"]),
            "Для этого заказа уже выставлен счёт с другими условиями",
            409,
        )
        return {"ref": o.ref}
    ref = str(uuid4())
    rate_info = {}
    if bot:
        from .sales import rub_catalog

        rubles = await rub_catalog(d)
        if rubles:
            from .core import setting

            require(
                chat
                and (await setting(d, "rub_catalog")).get("bot") is True
                and await stars_available(d),
                "Пополнение звёздами отключено",
                409,
            )
        require(
            method == "stars"
            and type(value) is int
            and (1 <= value <= 10000000 // STAR_KOPECKS if rubles else value in PACKS)
            and "stars" in await methods(d, "mini"),
            "Пополнение недоступно",
        )
        total = value
        title = f"Предоплата SbaVPN · {value} ед."
        if rubles:
            from .wallet import display

            value = total * STAR_KOPECKS
            require(
                value >= 100 * await minimum_rub(d), "Сумма меньше минимума пополнения"
            )
            rate_info = {"star_kopecks": STAR_KOPECKS}
            title = f"На баланс SbaVPN · {display(value, None)} за {total} ⭐"
    else:
        require(
            method in await funding_options(d)
            and 100 * await minimum_rub(d) <= value <= 10000000,
            "Проверьте сумму, способ оплаты и курс",
        )
        fx = await current_rate()
        require(fx, "Курс временно недоступен")
        cur = currencies[method]
        ratio = await coefficient(method)
        require(ratio, "Курс временно недоступен")
        total = int(
            (
                Decimal(value) * ratio * units[cur] / 100 / Decimal(fx["rate"])
            ).to_integral_value(rounding=ROUND_CEILING)
        )
        require(
            total > 0 and (method != "lave" or 10 <= total <= 1000000),
            "Сумма вне лимитов кассы",
        )
        title = f"Пополнение SbaVPN · {value // 100} ₽"

        def tag(exp):
            return digest(f"fund:{uid}:{method}:{value}:{total}:{exp}")[:40]

        if not quote:
            exp = now() + 600
            return dict(amount=total, currency=cur, quote=f"{exp}.{tag(exp)}")
        exp, _, sig = quote.partition(".")
        require(
            exp.isascii()
            and len(exp) == 10
            and exp.isdigit()
            and int(exp) > now()
            and sig.isascii()
            and hmac.compare_digest(sig, tag(exp)),
            "Курс изменился или расчёт устарел. Проверьте сумму заново.",
            409,
        )
        ref = str(
            UUID(hex=digest(f"fund-order:{uid}:{quote}" + intent)[:32], version=4)
        )
        if await one(d, orders, orders.c.uid == uid, orders.c.ref == ref):
            return {"ref": ref}
    previous = await one(
        d,
        orders,
        orders.c.uid == uid,
        orders.c.tid.is_(None),
        orders.c.method == method,
        orders.c.amount == total,
        orders.c.snapshot["intent"].as_string() == intent
        if intent
        else orders.c.snapshot["intent"].as_string().is_(None),
        orders.c.snapshot["deposit"].as_integer() == value,
        orders.c.status == "pending",
        orders.c.expires > now(),
    )
    if previous:
        return {"ref": previous.ref}
    require(
        await count(d, orders, orders.c.uid == uid, orders.c.created > now() - 60) < 6,
        "Слишком много заказов",
        429,
    )
    await bind(
        d,
        uid,
        intent,
        "fund:" + ref,
        value,
        star_kopecks=rate_info.get("star_kopecks", 0),
    )
    oid = await add(
        d,
        orders,
        uid=uid,
        tid=None,
        ref=ref,
        method=method,
        amount=total,
        currency=currencies[method],
        status="pending",
        expires=now() + 1800,
        snapshot={
            **({"intent": intent} if intent else {}),
            "deposit": value,
            "name": title,
            "chat": chat,
            **rate_info,
        },
    )
    await add(d, events, oid=oid, event="created")
    await enqueue(d, "invoice", oid)
    return {"ref": ref}
