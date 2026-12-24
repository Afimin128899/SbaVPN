"""Owner reports. Periods start at midnight Moscow time, live counts use now."""

from datetime import datetime, timedelta, timezone
from decimal import Decimal

from sqlalchemy import func, select

from .core import now, require, rows
from .integrations.payments import units
from .schema import events, orders, payments, subs, tariffs, users

PERIODS = {1: "Сегодня", 7: "7 дней", 30: "30 дней", 0: "Всё время"}
MSK = timezone(timedelta(hours=3))


async def overview(d, days=1):
    require(days in PERIODS)
    n = now()
    today = datetime.fromtimestamp(n, MSK).replace(
        hour=0, minute=0, second=0, microsecond=0
    )
    start = int((today - timedelta(days=days - 1)).timestamp()) if days else 0
    active = (subs.c.status == "active") & (subs.c.end > n)
    count = func.count()
    live = (
        (
            await d.execute(
                select(
                    count.filter(active & tariffs.c.trial).label("trials"),
                    count.filter(active & ~tariffs.c.trial).label("regular"),
                    func.count(func.distinct(subs.c.uid))
                    .filter(active)
                    .label("subscribers"),
                    count.filter(active & (subs.c.end <= n + 86400)).label("ending"),
                    count.filter(subs.c.status == "frozen").label("frozen"),
                ).select_from(subs.join(tariffs))
            )
        )
        .mappings()
        .one()
    )
    paid = (
        (
            await d.execute(
                select(
                    count.label("purchases"),
                    count.filter(orders.c.renew.is_not(None)).label("renewals"),
                    count.filter(
                        orders.c.snapshot["gift"].as_boolean().is_(True)
                    ).label("gifts"),
                    func.count(func.distinct(orders.c.uid)).label("buyers"),
                )
                .select_from(payments.join(orders))
                .where(payments.c.created.between(start, n), orders.c.tid.is_not(None))
            )
        )
        .mappings()
        .one()
    )
    # Restored subscriptions and unfulfilled orders are not trial activations.
    activated = await d.scalar(
        select(func.count(func.distinct(events.c.oid)))
        .select_from(events.join(orders))
        .where(
            events.c.event == "issued",
            events.c.created.between(start, n),
            orders.c.snapshot["trial"].as_boolean().is_(True),
        )
    )
    totals = await rows(
        d,
        select(payments.c.currency, func.sum(payments.c.amount).label("gross"))
        .select_from(payments.join(orders))
        .where(payments.c.created.between(start, n), orders.c.tid.is_not(None))
        .group_by(payments.c.currency)
        .order_by(payments.c.currency),
    )
    revenue = [
        f"{Decimal(x['gross']) / units[x['currency']]:f} {x['currency']}"
        for x in totals
        if x["currency"] in units
    ]
    registered = (
        (
            await d.execute(
                select(
                    count.label("total_users"),
                    count.filter(users.c.created.between(start, n)).label("joined"),
                ).select_from(users)
            )
        )
        .mappings()
        .one()
    )
    return dict(**live, **paid, **registered, activated=activated, revenue=revenue)
