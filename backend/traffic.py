"""Traffic purchases are independent from subscription renewal and trial grants."""

import json
import re
from pathlib import Path
from uuid import uuid4

from .core import add, cache, edit, enqueue, notify, now, one, require, setting
from .integrations.hexpartners import ProviderError, hexapi, sandbox
from .sales import methods, owned
from .schema import subs, tariffs, users, wallet_entries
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
    require(
        p in await packs(d, uid, sid, chat), "Цена изменилась. Выберите пакет заново."
    )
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
    if now() - o.created >= 604800:
        raise ProviderError("operation_unknown", 3600)
    try:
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
        message = f"Не удалось подключить пакет. На баланс вернулось {display(o.amount, None)}."
    else:
        sub = v["subscription"]
        require(
            v["custom_id"] == o.ref
            and sub["subscription_id"] == o.remote
            and v["gb_added"] == o.gb
            and 0 <= v["charged_minor"] <= o.cost
        )
        await edit(d, sales, i, status="issued", cost=v["charged_minor"], settled=now())
        if sub.get("traffic_limit_bytes"):
            await edit(d, subs, s.id, traffic_cap=sub["traffic_limit_bytes"])
        await enqueue(d, "sync", s.id, "pack-sync:" + o.ref)
        message = f"Добавлено {o.gb} ГБ для белых списков. С баланса списано {display(o.amount, None)}."
    await notify(d, o.uid, f"traffic:{i}:{s.id}", message)
