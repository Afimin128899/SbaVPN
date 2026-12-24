"""Explicit, revocable renewal and checkout after a specific confirmed deposit."""

import json
from uuid import uuid4

from fastapi import HTTPException
from sqlalchemy import select

from .core import add, cache, edit, enqueue, notify, now, one, require
from .integrations.hexpartners import ProviderError
from .sales import checkout, methods, owned
from .schema import orders, subs, tariffs, users
from .schema import purchases_after_topup as pending
from .wallet import balance, display, minimum_rub

RENEW_LEAD = 3600
RENEW_GRACE = 3600


def terms(t):
    return dict(
        tid=t.id, plan=t.plan, days=t.days, devices=t.devices, traffic=t.traffic
    )


def price(t):
    return t.prices.get("wallet", 0) * (100 - t.discount) // 100


async def configure(d, uid, sid, limit, tid):
    user = await one(d, users, users.c.id == uid, lock=True)
    s = await owned(d, uid, sid, True)
    data = {}
    if limit:
        t = await one(d, tariffs, tariffs.c.id == s.tid)
        require(
            user
            and not user.blocked
            and t
            and tid == t.id
            and t.enabled
            and not t.trial
            and t.days
            and s.status == "active"
            and not s.transition
            and s.end > now()
            and limit == price(t) > 0
            and "wallet" in await methods(d, "site"),
            "Условия изменились. Откройте подписку заново.",
        )
        data = dict(**terms(t), limit=limit, accepted=uuid4().hex)
    await edit(d, subs, sid, renew_terms=data)
    return {"limit": limit}


async def offer(d, uid, tid, renew, code, channel, v):
    t = await one(d, tariffs, tariffs.c.id == tid)
    s = await owned(d, uid, renew) if renew else None
    diff = v["amount"] - await balance(d, uid)
    if diff <= 0:
        return {}
    rub = max(await minimum_rub(d), (diff + 99) // 100)
    if rub > 100000:
        return {}
    token = uuid4().hex
    data = dict(
        **terms(t),
        uid=uid,
        renew=renew,
        end=s.end if s else 0,
        code=code,
        channel=channel,
        amount=v["amount"],
        extra=v["extra"],
        rub=rub,
    )
    await cache.set("intent:" + token, json.dumps(data), ex=600)
    return dict(intent=token, rub=rub)


async def read_offer(uid, token):
    raw = await cache.get("intent:" + token)
    require(raw, "Время подтверждения истекло. Откройте тариф заново.")
    data = json.loads(raw)
    require(data["uid"] == uid, "Доступ запрещён", 403)
    return data


async def binding(d, uid, token):
    if token:
        return await one(d, pending, pending.c.uid == uid, pending.c.consent == token)


async def bind(d, uid, token, source, deposit, *, star_kopecks=0):
    # The caller locks users first, then binds one consent to one immutable invoice.
    if not token:
        return
    previous = await binding(d, uid, token)
    if previous:
        require(previous.source == source, "Для этого заказа уже выставлен счёт", 409)
        return
    data = await read_offer(uid, token)
    expected = data["rub"] * 100
    if star_kopecks:
        expected = (expected + star_kopecks - 1) // star_kopecks * star_kopecks
    require(
        deposit == expected, "Сумма пополнения изменилась. Откройте расчёт заново.", 409
    )
    await add(
        d, pending, uid=uid, consent=token, source=source, terms=data, status="waiting"
    )


async def credited(d, uid, source):
    p = await one(
        d,
        pending,
        pending.c.uid == uid,
        pending.c.source == source,
        pending.c.status == "waiting",
        lock=True,
    )
    if p:
        await edit(d, pending, p.id, status="queued")
        await enqueue(d, "finish_purchase", p.id)


async def execute(d, j):
    auto = j.kind == "auto_renew"
    t = p = None
    if auto:
        sub = await one(d, subs, subs.c.id == j.target)
        if not sub:
            return
        uid = sub.uid
    else:
        p = await one(d, pending, pending.c.id == j.target)
        if not p or p.status != "queued":
            return
        uid = p.uid
    # Match the funding/binding lock order. Re-read state after acquiring the lock.
    user = await one(d, users, users.c.id == uid, lock=True)
    if auto:
        s = await owned(d, uid, j.target, True)
        a = s.renew_terms
        if (
            not a
            or j.key != f"auto:{s.id}:{s.end}:{a['accepted']}"
            or s.status not in ("active", "expired")
            or s.end <= now() - RENEW_GRACE
            or s.end > now() + RENEW_LEAD
        ):
            return
        tid, renew, code, channel = a["tid"], s.id, "", "site"
    else:
        p = await one(d, pending, pending.c.id == j.target, lock=True)
        if not p or p.status != "queued":
            return
        a = p.terms
        tid, renew, code, channel = a["tid"], a["renew"], a["code"], a["channel"]
    try:
        # A failed checkout must leave the already committed deposit intact.
        async with d.begin_nested():
            require(user and not user.blocked and (auto or now() - p.created <= 86400))
            t = await one(d, tariffs, tariffs.c.id == tid, lock=True)
            require(t and not t.trial and all(a[k] == v for k, v in terms(t).items()))
            if renew:
                s = await owned(d, uid, renew, True)
                require(auto or s.end == a["end"])
                if auto and await one(
                    d,
                    orders,
                    orders.c.renew == renew,
                    orders.c.snapshot["automation_key"].as_string() == j.key,
                ):
                    # The prior checkout committed; never debit this term again on replay.
                    return
                current_order = await one(
                    d,
                    orders,
                    orders.c.renew == renew,
                    orders.c.status.in_(["pending", "paid"]),
                )
                if current_order and auto:
                    # A manual renewal already in flight must settle first.
                    raise ProviderError("renewal_in_progress", 120)
                require(not current_order)
            else:
                require(
                    not await one(
                        d,
                        orders,
                        orders.c.uid == uid,
                        orders.c.tid == tid,
                        orders.c.created >= p.created,
                        orders.c.status.in_(["pending", "paid", "issued"]),
                    )
                )
            v = await checkout(
                d, uid, tid, "wallet", channel, code, renew, preview=True
            )
            require(
                0 < v["amount"] <= a["limit"]
                if auto
                else v["amount"] == a["amount"] and v["extra"] == a["extra"]
            )
            enough = await balance(d, uid) >= v["amount"]
            if auto and not enough and s.end > now():
                # Allow a last-minute deposit without turning consent off an hour early.
                raise ProviderError(
                    "wallet_funding_pending", min(300, s.end - now() + 1)
                )
            require(enough)
            result = await checkout(
                d,
                uid,
                tid,
                "wallet",
                channel,
                code,
                renew,
                quote=v["quote"],
                expected_end=s.end if renew else None,
                automation_key=j.key,
            )
    except (HTTPException, ProviderError) as exc:
        if (
            auto
            and isinstance(exc, ProviderError)
            and exc.code == "stale_subscription_term"
        ):
            await enqueue(d, "sync", s.id, "renew-sync:" + j.key)
            return
        retry = {
            "unavailable",
            "rate_limited",
            "upstream_unavailable",
            "insufficient_balance",
            "renewal_in_progress",
            "wallet_funding_pending",
        }
        if (
            isinstance(exc, ProviderError)
            and exc.code in retry
            and (
                (auto and now() + exc.delay < s.end + RENEW_GRACE)
                or (not auto and now() + exc.delay < p.created + 86400)
            )
        ):
            raise
        if auto:
            await edit(d, subs, s.id, renew_terms={})
            msg = "Автопродление отключено. Проверьте баланс и условия тарифа, чтобы продлить доступ вручную."
        else:
            await edit(d, pending, p.id, status="skipped")
            msg = "Покупку после пополнения выполнить не удалось. Средства остались на балансе. Проверьте подписки и условия тарифа."
        await notify(d, uid, "skip:" + j.key, msg)
    else:
        if p:
            oid = await d.scalar(
                select(orders.c.id).where(orders.c.uid == uid, orders.c.ref == result["ref"])
            )
            await edit(d, pending, p.id, status="ordered", oid=oid)
        if auto:
            await notify(
                d,
                uid,
                "renewed:" + j.key,
                "Автопродление · списано "
                + display(v["amount"], None)
                + ". Готовим подписку.",
            )


async def trial_offer(d, u, s):
    if not u.marketing or not await methods(d, "rub_chat"):
        return None
    if await one(
        d, subs, subs.c.uid == u.id, subs.c.end > now(), subs.c.status == "active"
    ):
        return None
    if await one(
        d,
        orders,
        orders.c.uid == u.id,
        orders.c.tid.is_not(None),
        orders.c.amount > 0,
        orders.c.status.in_(["issued", "paid"]),
    ):
        return None
    q = (
        select(tariffs)
        .where(
            tariffs.c.enabled,
            ~tariffs.c.trial,
            tariffs.c.days > 0,
            tariffs.c.devices >= s.devices,
            tariffs.c.prices["wallet"].as_integer() > 0,
        )
        .order_by(
            (tariffs.c.days == 30).desc(),
            tariffs.c.devices,
            tariffs.c.days,
            tariffs.c.id,
        )
        .limit(1)
    )
    return (await d.execute(q)).mappings().first()
