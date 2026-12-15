"""Traffic purchases are independent from subscription renewal and trial grants."""

import json
import re
from decimal import ROUND_CEILING, Decimal
from pathlib import Path
from uuid import uuid4

from sqlalchemy import select

from .core import add, cache, edit, enqueue, notify, now, one, require, setting
from .integrations.hexpartners import ProviderError, hexapi, sandbox
from .sales import methods, owned, subvalues
from .schema import orders, subs, tariffs, users, wallet_entries
from .schema import traffic_sales as sales
from .wallet import debit, display

DEFAULT_PRICES = json.loads(
    (Path(__file__).resolve().parents[1] / "scripts/traffic-prices.json").read_text()
)


async def catalog(d):
    data = await hexapi.plans()
    prices = {**DEFAULT_PRICES, **await setting(d, "traffic_prices")}
    result = []
    for group, source in (("term", data), ("lifetime", data.get("lifetime") or {})):
        for p in source.get("traffic_packs") or []:
            gb, cost = p["gb"], p["price_minor"]
            require(type(gb) is int and gb > 0 and type(cost) is int and cost > 0)
            key = f"{group}_{gb}"
            fixed = prices.get(key, 0)
            amount = fixed * 100
            result.append(
                dict(key=key, gb=gb, cost=cost, amount=amount, fixed=fixed, group=group)
            )
    return result


async def packs(d, uid, sid, chat):
    s = await owned(d, uid, sid)
    t = await one(d, tariffs, tariffs.c.id == s.tid)
    require(
        not t.trial
        and not s.transition
        and s.status == "active"
        and s.end > now()
        and (s.traffic_cap or t.traffic),
        "Для этой подписки докупка недоступна",
    )
    require(
        "wallet" in await methods(d, "rub_chat" if chat else "site"),
        "Оплата с баланса недоступна",
    )
    info = await hexapi.info(s.remote)
    require(
        info.get("subscription_id") == s.remote
        and info.get("is_trial") is False
        and info.get("status") == "active"
        and info.get("device_enrollment") != "transition_pending"
        and (info.get("traffic_limit_bytes") or 0) > 0,
        "Нет активного пакета белых списков",
    )
    group = "term" if t.days else "lifetime"
    return [p for p in await catalog(d) if p["group"] == group and p["amount"] > 0]


async def offers(d, uid, sid, chat):
    result = []
    for p in await packs(d, uid, sid, chat):
        ref = uuid4().hex
        await cache.set(
            "pack:" + ref, json.dumps([uid, sid, p, chat, sandbox()]), ex=300
        )
        result.append(dict(gb=p["gb"], amount=p["amount"], quote=ref))
    return result


async def upgrade_targets(d, s, t):
    if t.trial or not t.days or s.transition or s.status != "active" or s.end <= now():
        return []
    return (
        (
            await d.execute(
                select(tariffs)
                .where(
                    tariffs.c.enabled,
                    ~tariffs.c.trial,
                    tariffs.c.days == t.days,
                    tariffs.c.devices > t.devices,
                )
                .order_by(tariffs.c.devices)
                .limit(20)
            )
        )
        .mappings()
        .all()
    )


async def upgrade_price(d, uid, sid, tid, chat):
    s = await owned(d, uid, sid)
    t = await one(d, tariffs, tariffs.c.id == s.tid)
    target = next((x for x in await upgrade_targets(d, s, t) if x.id == tid), None)
    require(
        target and "wallet" in await methods(d, "rub_chat" if chat else "site"),
        "Смена тарифа недоступна",
    )
    require(
        not await one(
            d, orders, orders.c.renew == sid, orders.c.status.in_(["pending", "paid"])
        ),
        "Дождитесь завершения продления",
    )
    fx = json.loads(await cache.get("usd:rub") or "null")
    require(
        fx and now() - fx["updated"] < 86400 and Decimal(fx["rate"]) > 0,
        "Нет свежего курса",
    )
    q = await hexapi.upgrade_quote(s.remote, target.plan)
    cost = q["charge_minor"]
    require(
        q["subscription_id"] == s.remote
        and q["new_plan_uuid"] == target.plan
        and type(cost) is int
        and cost > 0,
        "Нет доступного предложения",
    )
    amount = int(
        (Decimal(fx["rate"]) * cost * Decimal("1.30")).to_integral_value(
            rounding=ROUND_CEILING
        )
    )
    return dict(
        upgrade_tid=tid,
        target_plan=target.plan,
        source=s.tid,
        gb=0,
        cost=cost,
        amount=amount,
        name=target.name,
        days=target.days,
    )


async def upgrade_offer(d, uid, sid, tid, chat):
    p = await upgrade_price(d, uid, sid, tid, chat)
    ref = uuid4().hex
    await cache.set("pack:" + ref, json.dumps([uid, sid, p, chat, sandbox()]), ex=300)
    return ref, p


async def purchase(d, uid, ref, chat):
    require(re.fullmatch("[a-f0-9]{32}", ref))
    require(await one(d, users, users.c.id == uid, ~users.c.blocked, lock=True))
    existing = await one(d, sales, sales.c.ref == ref, sales.c.uid == uid)
    if existing:
        return dict(sid=existing.sid, status=existing.status)
    raw = await cache.get("pack:" + ref)
    require(raw, "Цена устарела. Выберите пакет заново.")
    owner, sid, p, channel, test = json.loads(raw)
    require(uid == owner and channel == chat and test == sandbox(), "Недоступно", 403)
    s = await owned(d, uid, sid, True)
    require(
        not await one(d, sales, sales.c.sid == sid, sales.c.status == "pending"),
        "Предыдущий пакет ещё подключается",
    )
    choices = (
        [await upgrade_price(d, uid, sid, p["upgrade_tid"], chat)]
        if p.get("upgrade_tid")
        else await packs(d, uid, sid, chat)
    )
    require(p in choices, "Цена изменилась. Выберите пакет заново.")
    require(
        (await hexapi.balance())["spendable_minor"] >= p["cost"],
        "Пакет временно недоступен",
    )
    await debit(d, uid, p["amount"], "pack:" + ref)
    i = await add(
        d,
        sales,
        uid=uid,
        sid=sid,
        ref=ref,
        remote=s.remote,
        gb=p["gb"],
        upgrade_tid=p.get("upgrade_tid"),
        target_plan=p.get("target_plan", ""),
        cost=p["cost"],
        amount=p["amount"],
        sandbox=test,
        status="pending",
    )
    await enqueue(d, "traffic", i)
    return dict(sid=sid, status="pending")


async def issue(d, i):
    o = await one(d, sales, sales.c.id == i, lock=True)
    if o.status != "pending":
        return
    s = await owned(d, o.uid, o.sid, True)
    require(s.remote == o.remote and o.sandbox == sandbox())
    try:
        if now() - o.created >= 604800:
            op = (await hexapi.operation(o.ref))["operation"]
            if op["status"] != "done" or op["custom_id"] != o.ref:
                raise ProviderError("operation_unknown", 3600)
            v = op["result"]
        elif o.upgrade_tid:
            v = await hexapi.upgrade(o.remote, o.target_plan, o.ref, o.cost)
        else:
            v = await hexapi.traffic(o.remote, o.gb, o.ref, o.cost)
    except ProviderError as e:
        if e.code not in {
            "max_charge_exceeded",
            "trial_no_traffic",
            "unsupported_for_product",
            "insufficient_balance",
        }:
            raise
        await add(
            d, wallet_entries, uid=o.uid, amount=o.amount, ref="pack-refund:" + o.ref
        )
        await edit(d, sales, i, status="refunded", settled=now())
        action = "сменить тариф" if o.upgrade_tid else "подключить пакет"
        message = f"Не удалось {action}. На баланс вернулось {display(o.amount, None)}."
    else:
        sub = v["subscription"]
        require(
            v["custom_id"] == o.ref
            and sub["subscription_id"] == o.remote
            and (
                sub.get("plan_uuid") == o.target_plan
                if o.upgrade_tid
                else v["gb_added"] == o.gb
            )
            and 0 <= v["charged_minor"] <= o.cost
        )
        await edit(d, sales, i, status="issued", cost=v["charged_minor"], settled=now())
        if o.upgrade_tid:
            await edit(
                d, subs, s.id, tid=o.upgrade_tid, renew_terms={}, **subvalues(sub)
            )
        elif sub.get("traffic_limit_bytes"):
            await edit(d, subs, s.id, traffic_cap=sub["traffic_limit_bytes"])
        await enqueue(d, "sync", s.id, "pack-sync:" + o.ref)
        message = f"Добавлено {o.gb} ГБ для белых списков. С баланса списано {display(o.amount, None)}."
        if o.upgrade_tid:
            message = "Тариф изменён. Обновите профиль в VPN-приложении."
    await notify(d, o.uid, f"traffic:{i}:{s.id}", message)
