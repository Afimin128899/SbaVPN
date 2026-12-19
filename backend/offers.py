"""Personal, single-use offers built on the existing promo redemption ledger."""

import secrets

from sqlalchemy import String, cast, func, or_, select

from .core import add, notify, now, one, require, setting
from .schema import notes, orders, promos, subs, tariffs, users, uses, visits

PREFIX = "PERSONAL_"


def discount_price(kopecks, percent):
    # Round half up to whole rubles, without floating-point money arithmetic.
    return max(100, (kopecks * (100 - percent) + 5000) // 10000 * 100)


async def active(d, uid):
    return (
        await d.execute(
            select(promos)
            .where(
                promos.c.uid == uid,
                promos.c.code.startswith(PREFIX, autoescape=True),
                promos.c.enabled,
                promos.c.expires > now(),
                ~promos.c.id.in_(select(uses.c.pid)),
            )
            .order_by(promos.c.id.desc())
            .limit(1)
        )
    ).mappings().first()


async def issue(d, uid, percent=None):
    require(percent is None or type(percent) is int and percent in (10, 15))
    user = await one(d, users, users.c.id == uid, lock=True)
    require(user and not user.blocked, "Пользователь недоступен")
    existing = await active(d, uid)
    if existing:
        return existing
    pid = await add(
        d, promos, uid=uid, code=PREFIX + secrets.token_hex(12).upper(),
        percent=percent or secrets.choice((10, 15)), quota=1,
        expires=now() + 86400, currency="RUB",
    )
    return await one(d, promos, promos.c.id == pid)


async def schedule(d):
    if (await setting(d, "offer_settings")).get("enabled", True) is False:
        return
    stamp = now()
    last = func.coalesce(
        select(func.max(visits.c.created)).where(
            visits.c.uid == users.c.id, visits.c.channel == "bot"
        ).correlate(users).scalar_subquery(), users.c.created,
    )
    trial_end = select(func.max(subs.c.end)).join(tariffs).where(
        subs.c.uid == users.c.id, tariffs.c.trial,
        subs.c.status.in_(("active", "expired")), subs.c.end > 0,
    ).correlate(users).scalar_subquery()
    paid = select(orders.c.id).join(tariffs, orders.c.tid == tariffs.c.id).where(
        orders.c.uid == users.c.id, ~tariffs.c.trial,
        orders.c.status.in_(("paid", "issued")),
    ).exists()
    trial_key = "offer-trial:" + cast(users.c.id, String) + ":" + cast(trial_end, String)
    inactive_key = "offer-inactive:" + cast(users.c.id, String) + ":" + cast(last, String)
    trial_due = (trial_end <= stamp - 4 * 3600) & ~paid & ~select(notes.c.id).where(notes.c.key == trial_key).exists()
    inactive_due = (last <= stamp - 4 * 86400) & ~select(notes.c.id).where(notes.c.key == inactive_key).exists()
    candidates = (await d.execute(
        select(users.c.id, trial_end.label("trial_end"), last.label("last"))
        .where(users.c.marketing, ~users.c.blocked, or_(trial_due, inactive_due))
        .order_by(users.c.id).limit(100)
    )).mappings()
    for candidate in candidates:
        # A persistent event marker prevents daily or restart-triggered repeat offers.
        trial = candidate.trial_end and candidate.trial_end <= stamp - 4 * 3600 and not await d.scalar(
            select(orders.c.id).join(tariffs, orders.c.tid == tariffs.c.id).where(
                orders.c.uid == candidate.id, ~tariffs.c.trial,
                orders.c.status.in_(("paid", "issued")),
            ).limit(1)
        )
        marker = f"offer-trial:{candidate.id}:{candidate.trial_end}" if trial else f"offer-inactive:{candidate.id}:{candidate.last}"
        if await one(d, notes, notes.c.key == marker):
            marker = f"offer-inactive:{candidate.id}:{candidate.last}"
        if await one(d, notes, notes.c.key == marker):
            continue
        offer = await active(d, candidate.id)
        if offer:
            continue
        offer = await issue(d, candidate.id)
        # Store a sent marker separately; only the actionable offer is enqueued.
        await add(d, notes, uid=candidate.id, key=marker, body="", sent=True)
        if trial and candidate.last <= stamp - 4 * 86400:
            inactive_marker = f"offer-inactive:{candidate.id}:{candidate.last}"
            if not await one(d, notes, notes.c.key == inactive_marker):
                await add(d, notes, uid=candidate.id, key=inactive_marker, body="", sent=True)
        await notify(d, candidate.id, f"personal-offer:{offer.id}:{marker}",
                     f"Для вас персональная скидка {offer.percent}% на подписку SbaVPN. Действует 24 часа. Специальная цена будет показана перед оплатой.")
