import hmac
import json
from datetime import datetime
from decimal import Decimal
from uuid import UUID, uuid4

from sqlalchemy import delete, select, update

from backend.access import renewable
from backend.core import (
    add,
    cache,
    count,
    digest,
    edit,
    enqueue,
    env,
    notify,
    now,
    one,
    require,
    rows,
    seal,
    setting,
)
from backend.referrals import percent
from backend.schema import (
    events,
    ledger,
    orders,
    payments,
    promos,
    providers,
    refs,
    rewards,
    subs,
    tariffs,
    users,
    uses,
    wallet_entries,
)

from .funding import credits
from .integrations.hexpartners import ProviderError, hexapi, purchase, sandbox
from .integrations.payments import adapters, amount, configured, currencies, match
from .trial import require_membership
from .wallet import credit_topup, current_rate, debit


async def methods(d, channel):
    if channel == "rub_chat":
        cfg = await setting(d, "rub_catalog")
        return (
            ["wallet"]
            if cfg.get("enabled")
            and cfg.get("bot") is True
            and "wallet" in await methods(d, "site")
            else []
        )
    return [
        m
        for m in (await d.scalars(select(providers.c.name).where(providers.c.enabled)))
        if configured(m) and (m == "stars") == (channel != "site")
    ]


async def rub_catalog(d):
    return bool((await setting(d, "rub_catalog")).get("enabled"))


def lifetime_id():
    """Publish one lifetime offer, including on installations with legacy duplicates."""
    t = tariffs.alias("lifetime_offer")
    return (
        select(t.c.id)
        .where(t.c.enabled, ~t.c.trial, t.c.days == 0)
        .order_by((t.c.devices == 15).desc(), t.c.position, t.c.id)
        .limit(1)
        .scalar_subquery()
    )


async def catalog(d, channel):
    allowed = await methods(d, channel)
    if channel == "mini" and await rub_catalog(d):
        allowed = ["wallet"] if "wallet" in await methods(d, "site") else []
    plans = await rows(
        d,
        select(tariffs)
        .where(
            tariffs.c.enabled, (tariffs.c.days > 0) | (tariffs.c.id == lifetime_id())
        )
        .order_by(tariffs.c.position, tariffs.c.id),
    )
    for t in plans:
        if not t["days"]:
            t["name"] = "Навсегда"
        t.pop("cost")
        t.pop("plan")
        t["prices"] = {m: p for m, p in t["prices"].items() if m in allowed}
    return plans


def claimed_plans(uid):
    """Match checkout even while a free order is waiting for provisioning."""
    return (
        select(subs.c.tid)
        .where(subs.c.uid == uid)
        .union(
            select(orders.c.tid).where(
                orders.c.uid == uid, orders.c.status.in_(["paid", "issued"])
            )
        )
    )


async def trial_consumed(d, uid):
    """Offer the free trial before first VPN access, not after a new plan is published."""
    if await d.scalar(select(subs.c.id).where(subs.c.uid == uid).limit(1)):
        return True
    return bool(
        await d.scalar(
            select(orders.c.id)
            .where(
                orders.c.uid == uid,
                orders.c.tid.is_not(None),
                orders.c.status.in_(("paid", "issued", "refunded")),
            )
            .limit(1)
        )
    )


async def used_trials(d, uid):
    # Existing clients expect IDs of trial cards to suppress, not an eligibility boolean.
    if not await trial_consumed(d, uid):
        return []
    return list(await d.scalars(select(tariffs.c.id).where(tariffs.c.trial)))


async def available_trial(d, uid):
    if await trial_consumed(d, uid):
        return None
    return (
        await d.execute(
            select(tariffs.c.id, tariffs.c.days)
            .where(
                tariffs.c.enabled,
                tariffs.c.trial,
                tariffs.c.cost == 0,
                tariffs.c.days > 0,
                tariffs.c.devices > 0,
            )
            .order_by(tariffs.c.position, tariffs.c.id)
            .limit(1)
        )
    ).first()


async def owned(d, uid, sid, lock=False):
    require(type(sid) is int and 0 < sid <= 2147483647, "Подписка не найдена", 404)
    s = await one(d, subs, subs.c.uid == uid, subs.c.id == sid, lock=lock)
    require(s, "Подписка не найдена", 404)
    return s


async def restore_subscriptions(d, u):
    # Only import subscriptions proven by the authenticated Telegram identity.
    require(
        await cache.set(f"recover:{u.id}", 1, ex=30, nx=True),
        "Повторите через 30 секунд",
        429,
    )
    user = await one(d, users, users.c.id == u.id, lock=True)
    require(user and not user.blocked and user.tg)
    require(
        not await count(
            d,
            orders,
            (orders.c.uid == user.id)
            | (orders.c.snapshot["recipient"].as_integer() == user.id),
            orders.c.status == "paid",
        ),
        "Дождитесь выдачи оплаченного заказа.",
    )
    tids = {
        r["plan"]: r["id"] for r in await rows(d, select(tariffs.c.id, tariffs.c.plan))
    }
    found, skipped, offset = 0, 0, 0
    while True:
        page = await hexapi.by_telegram(user.tg, offset)
        items = page["items"]
        for item in items:
            if (
                item.get("telegram_id") != user.tg
                or item.get("external_user_id") not in (None, "", f"sba-{user.id}")
                or (
                    env("VPN_BOT_ID")
                    and item.get("bot_id") not in (None, env("VPN_BOT_ID"))
                )
                or item.get("is_lifetime")
                or item.get("plan_uuid") not in tids
                or not item.get("end_date")
            ):
                skipped += 1
                continue
            sid = item["subscription_id"]
            existing = await one(d, subs, subs.c.remote == sid)
            if existing:
                continue
            detail = await hexapi.info(sid)
            require(
                detail.get("telegram_id") == user.tg
                and detail["subscription_id"] == sid
                and detail["plan_uuid"] == item["plan_uuid"]
                and detail.get("external_user_id") == item.get("external_user_id")
                and detail.get("bot_id") == item.get("bot_id"),
                "Владелец или тариф изменился. Повторите проверку.",
            )
            i = await add(
                d,
                subs,
                uid=user.id,
                tid=tids[item["plan_uuid"]],
                remote=sid,
                **subvalues(detail),
            )
            if detail.get("created_at"):
                await edit(
                    d,
                    subs,
                    i,
                    created=int(
                        datetime.fromisoformat(detail["created_at"]).timestamp()
                    ),
                )
            found += 1
            if found >= 10:
                return dict(imported=found, skipped=skipped, more=True)
        offset += len(items)
        if not items or offset >= page["total"]:
            break
    return dict(imported=found, skipped=skipped, more=False)


async def checkout(
    d,
    uid,
    tid,
    method,
    channel,
    code="",
    renew=None,
    preview=False,
    manual=False,
    quote=None,
    expected_end=None,
    automation_key=None,
    gift=False,
):
    u = await one(d, users, users.c.id == uid, lock=True)
    require(u and not u.blocked)
    if channel == "mini" and method == "wallet":
        channel = "rub_chat"
    if quote and not preview:
        # A committed checkout can still be recovered if the tariff, price or term changed.
        replay_ref = str(
            UUID(hex=digest(f"order:{uid}:{channel}:{quote}")[:32], version=4)
        )
        previous = await one(d, orders, orders.c.uid == uid, orders.c.ref == replay_ref)
        if previous:
            require(
                previous.tid == tid and previous.renew == renew, "Заказ уже создан", 409
            )
            require(bool(previous.snapshot.get("gift")) == gift)
            return dict(
                ref=previous.ref,
                amount=previous.amount,
                currency=previous.currency,
                extra=previous.snapshot["extra"],
            )
    t = await one(d, tariffs, tariffs.c.id == tid, tariffs.c.enabled)
    require(t, "Тариф недоступен")
    s = await owned(d, uid, renew, True) if renew else None
    if s:
        from .schema import traffic_sales

        require(
            not await one(
                d,
                traffic_sales,
                traffic_sales.c.sid == s.id,
                traffic_sales.c.status == "pending",
                traffic_sales.c.upgrade_tid.is_not(None),
            ),
            "Дождитесь смены тарифа",
        )
        if s.transition:
            raise ProviderError("unsupported_for_product")
        require(
            s.tid == tid and renewable(s.status, s.end, t, s.transition),
            "Продление недоступно",
        )
    if s and not preview:
        require(
            not await one(d, orders, orders.c.renew == s.id, orders.c.status == "paid"),
            "Продление уже выполняется",
            409,
        )
    if t.trial:
        require(
            t.cost == 0 and t.days > 0 and t.devices > 0, "Пробный тариф недоступен"
        )
        require(
            not await trial_consumed(d, uid),
            "Пробный доступ только до первого подключения VPN.",
        )
    if not t.days and not manual:
        require(
            t.id == await d.scalar(select(lifetime_id())),
            "Откройте актуальный тариф «Навсегда»",
            409,
        )
    if method == "stars" and not t.trial and not manual and not gift:
        require(not await rub_catalog(d), "Выберите тариф заново", 409)
    prepaid = method == "prepaid"
    if prepaid:
        require(channel == "mini" and not t.trial and not manual, "Недоступно")
        method = "stars"
    if t.trial or manual:
        method = "free"
    else:
        require(
            method in t.prices and method in await methods(d, channel),
            "Способ оплаты недоступен",
        )
    currency = currencies.get(method, "FREE")
    price = t.prices.get(method, 0) * (100 - t.discount) // 100
    if prepaid:
        method = "prepaid"
    p = None
    if not gift and not code and price >= 100 and currency == "RUB" and not t.trial and not manual and not automation_key:
        from .offers import active

        personal = await active(d, uid)
        if personal:
            code = personal.code
    if code:
        p = await one(
            d,
            promos,
            promos.c.code == code.upper().strip(),
            promos.c.enabled,
            lock=True,
        )
        require(
            p
            and not t.trial
            and (t.days > 0 or not p.extra)
            and p.tid in (None, tid)
            and p.uid in (None, uid)
            and (not p.expires or p.expires > now())
            and (not p.fixed or p.currency == currency),
            "Промокод не подходит",
        )
        require(
            not await count(d, uses, uses.c.pid == p.id, uses.c.uid == uid)
            and await count(d, uses, uses.c.pid == p.id) < p.quota,
            "Лимит промокода исчерпан",
        )
        price = max(0, price * (100 - p.percent) // 100 - p.fixed)
        from .offers import PREFIX, discount_price

        if p.code.startswith(PREFIX) and p.uid == uid and currency == "RUB":
            base = t.prices.get(method, 0) * (100 - t.discount) // 100
            require(base >= 100, "Для персонального предложения выберите тариф от 1 ₽")
            price = discount_price(base, p.percent)
        elif p.code.startswith(PREFIX):
            require(False, "Персональная скидка доступна только для рублёвой покупки")
    snap = dict(
        name=t.name,
        trial=t.trial,
        lifetime=t.days == 0,
        plan=t.plan,
        remote=s.remote if s else "",
        extra=p.extra if p else 0,
    )
    if gift:
        require(method != "prepaid" and not automation_key)
        require(
            not (manual or t.trial or renew or code) and price > 0,
            "Подарок доступен только для платного тарифа без промокода.",
        )
        snap["gift"] = True
    result = dict(amount=price, currency=currency, extra=snap["extra"])

    # Bind the reviewed price and service parameters to the user and channel.
    def sign(expires):
        terms = [
            uid,
            channel,
            tid,
            renew,
            method,
            code.strip().upper(),
            snap,
            t.days,
            t.devices,
            t.traffic,
            result,
            expires,
        ]
        if s:
            terms.append(s.end)
        return digest("checkout:" + json.dumps(terms, sort_keys=True))[:24]

    if method == "lave" and price:
        require(10 <= price <= 1000000, "Для Lave Pay допустимо от 0,10 до 10 000 USD")
    if preview:
        expiry = now() + 600
        answer = dict(result, quote=f"{expiry}.{sign(expiry)}")
        if not gift and method == "wallet" and price:
            from .automatic import offer

            answer.update(await offer(d, uid, tid, renew, code, channel, answer))
        return answer
    if quote is not None:
        stamp, _, signature = quote.partition(".")
        require(
            stamp.isascii()
            and stamp.isdigit()
            and len(stamp) == 10
            and int(stamp) > now()
            and signature.isascii()
            and hmac.compare_digest(signature, sign(int(stamp))),
            "Расчёт устарел или условия изменились. Проверьте стоимость ещё раз.",
            409,
        )
    if not manual:
        require(
            await count(d, orders, orders.c.uid == uid, orders.c.created > now() - 60)
            < 5,
            "Слишком много заказов",
            429,
        )
        pending = await one(
            d,
            orders,
            orders.c.uid == uid,
            orders.c.tid == tid,
            orders.c.renew == renew,
            orders.c.method == method,
            orders.c.snapshot["extra"].as_integer() == snap["extra"],
            orders.c.snapshot["gift"].as_boolean().is_(True)
            if gift
            else orders.c.snapshot["gift"].as_boolean().is_not(True),
            orders.c.amount == price,
            orders.c.status == "pending",
            orders.c.expires > now(),
        )
        if pending and not code and not await count(d, uses, uses.c.oid == pending.id):
            return dict(result, ref=pending.ref)
    if s and not manual:
        require(
            not await one(
                d, orders, orders.c.renew == s.id, orders.c.status == "pending"
            ),
            "Продление уже выполняется. Дождитесь окончания оплаты.",
            409,
        )
    if not s and method == "wallet" and price:
        require(
            not await one(
                d,
                orders,
                orders.c.uid == uid,
                orders.c.tid == tid,
                orders.c.renew.is_(None),
                orders.c.method == "wallet",
                orders.c.status == "paid",
            ),
            "Заказ этого тарифа уже оплачен. Дождитесь выдачи.",
            409,
        )
    if prepaid and price:
        require(
            await credits(d, uid) >= price,
            "Недостаточно единиц SbaVPN. Пополните баланс.",
            409,
        )
    if t.trial:
        await require_membership(u.tg)
    data = await hexapi.plans()
    plan = (
        data.get("trial")
        if t.trial
        else next(
            (
                a
                for a in data["plans"]
                if a["plan_uuid"] == t.plan and a["managed_devices_available"]
            ),
            None,
        )
    )
    if not t.days:
        lifetime = data.get("lifetime") or {}
        require(
            lifetime.get("available") and not t.trial,
            "Бессрочная подписка временно недоступна",
        )
        plan = dict(
            lifetime, days=0, traffic_limit_bytes=lifetime["limited_traffic_bytes"]
        )
    require(
        plan
        and plan["plan_uuid"] == t.plan
        and plan["days"] == t.days
        and plan["devices"] == t.devices
        and (plan.get("traffic_limit_bytes") or 0) == t.traffic,
        "Обновите параметры тарифа",
    )
    cost = t.cost
    if t.trial:
        require(plan["available"] is True and plan.get("price_minor", 0) == 0)
    else:
        if s:
            current = await hexapi.info(s.remote)
            if current.get("device_enrollment") == "transition_pending":
                raise ProviderError("unsupported_for_product")
            if expected_end is not None:
                try:
                    current_end = int(
                        datetime.fromisoformat(current["end_date"]).timestamp()
                    )
                except (KeyError, ValueError, TypeError):
                    raise ProviderError("unavailable", 60) from None
                if expected_end != current_end:
                    raise ProviderError("stale_subscription_term")
            require(
                current["plan_uuid"] == t.plan
                and current["status"] != "frozen"
                and not current["is_trial"]
            )
        cost = await hexapi.quote(s.remote) if s else plan["price_minor"]
        if (await hexapi.balance())["spendable_minor"] < cost:
            raise ProviderError("insufficient_balance")
        limit = t.cost
        if cost > limit and currency == "RUB":
            fx = await current_rate()
            if fx and Decimal(fx["rate"]) > 0 and now() - fx["updated"] < 86400:
                limit = max(limit, int(Decimal(price) / Decimal(fx["rate"])))
        elif currency == "USD":
            limit = max(limit, price)
        require(
            cost <= limit,
            "Продажи временно приостановлены",
            503,
        )
    ref = replay_ref if quote else str(uuid4())
    if automation_key:
        snap["automation_key"] = automation_key
    if not gift:
        snap["vpn_request"] = purchase(ref, uid, cost, snap, u.tg)
    oid = await add(
        d,
        orders,
        uid=uid,
        tid=tid,
        renew=renew,
        ref=ref,
        method=method,
        amount=price,
        currency=currency,
        cost=cost,
        status="pending" if price else "paid",
        expires=now() + 1800,
        snapshot=snap,
    )
    if p:
        await add(d, uses, pid=p.id, uid=uid, oid=oid)
    await add(d, events, oid=oid, event="created" if price else "grant")
    if price and method == "prepaid":
        o = await one(d, orders, orders.c.id == oid)
        await paid(d, o, "prepaid:" + ref, price, "XTR", 0)
    elif price and method == "wallet":
        await debit(d, uid, price, ref)
        o = await one(d, orders, orders.c.id == oid)
        await paid(d, o, "wallet:" + ref, amount(o), "RUB", 0)
    else:
        await enqueue(d, "invoice" if price else "issue", oid)
    return dict(result, ref=ref)


async def paid(d, o, charge, value, currency, fee=None):
    match(o, value, currency)
    existing = await one(d, payments, payments.c.oid == o.id)
    if existing:
        if existing.charge != charge and not await count(
            d,
            events,
            events.c.oid == o.id,
            events.c.event == "duplicate_charge_review",
            events.c.detail == charge,
        ):
            await add(
                d, events, oid=o.id, event="duplicate_charge_review", detail=charge
            )
            from .operations import owners

            await owners(
                d,
                "duplicate-charge:" + digest(charge)[:24],
                f"Заказ №{o.id}: подтверждены два разных платежа. Сверьте возврат лишнего платежа.",
            )
        return
    require(o.amount > 0 and o.status in ("pending", "expired"))
    await add(
        d,
        payments,
        oid=o.id,
        charge=charge,
        amount=o.amount,
        currency=currency,
        fee=fee,
    )
    await add(d, events, oid=o.id, event="paid")
    if o.tid is None:
        value = o.snapshot["deposit"]
        require(value > 0)
        if o.method == "stars":
            require(currency == "XTR")
            if "star_kopecks" in o.snapshot:
                from .wallet import display

                rate = o.snapshot["star_kopecks"]
                require(type(rate) is int and rate > 0 and value == o.amount * rate)
                await credit_topup(d, o.uid, value, "fund:" + o.ref)
                label = display(value, None)
            else:
                require(value == o.amount)
                label = f"{value} ед. SbaVPN"
        else:
            require(o.method in ("xrocket", "usdt", "ton", "lave"))
            await credit_topup(d, o.uid, value, "fund:" + o.ref)
            label = f"{value // 100} ₽"
        await edit(d, orders, o.id, status="credited")
        await notify(
            d,
            o.uid,
            "fund:" + o.ref,
            f"Баланс пополнен на {label}.",
        )
        return
    if o.snapshot.get("gift"):
        await edit(d, orders, o.id, status="gift")
        await notify(
            d,
            o.uid,
            "pay:" + o.ref,
            "Подарок оплачен. Откройте /gift и выберите заказ №"
            + str(o.id)
            + ", чтобы скопировать ссылку.",
        )
        return
    await edit(d, orders, o.id, status="paid")
    await enqueue(d, "issue", o.id)
    from .operations import emit, money

    await emit(
        d,
        o.uid,
        f"purchase:{o.id}",
        ("Продление" if o.renew else "Покупка")
        + f" · {o.snapshot.get('name', 'VPN')} · {money(o.amount, o.currency)}",
    )
    await notify(d, o.uid, "pay:" + o.ref, "Оплата получена. Подготавливаем подписку.")


def gift_token(o):
    return f"{o.id}_" + digest(f"gift:{o.id}:{o.ref}")[:32]


def gift_link(o):
    return f"https://t.me/{env('BOT_USERNAME')}?start=gift_{gift_token(o)}"


async def receive_gift(d, user, token, *, confirm=False):
    number, _, signature = token.partition("_")
    invalid = "Ссылка недействительна или подарок уже активирован."
    require(
        number.isascii()
        and number.isdigit()
        and len(number) <= 18
        and signature.isascii(),
        invalid,
    )
    o = await one(d, orders, orders.c.id == int(number), lock=confirm)
    require(
        o
        and o.status == "gift"
        and o.snapshot.get("gift")
        and hmac.compare_digest(token, gift_token(o)),
        invalid,
    )
    require(
        user.id != o.uid and not user.blocked, "Передайте ссылку другому пользователю."
    )
    if confirm:
        snap = dict(o.snapshot, recipient=user.id, accepted=now())
        snap["vpn_request"] = purchase(o.ref, user.id, o.cost, snap, user.tg)
        await edit(d, orders, o.id, status="paid", snapshot=snap)
        await add(d, events, oid=o.id, event="gift_claimed")
        await enqueue(d, "issue", o.id)
    return o.snapshot["name"]


async def stars(d, tg, ref, total, currency, charge=None):
    o = await one(d, orders, orders.c.ref == ref, orders.c.method == "stars", lock=True)
    require(o and await one(d, users, users.c.tg == tg, users.c.id == o.uid))
    match(o, total, currency)
    if charge:
        await paid(d, o, "stars:" + charge, total, currency)
    else:
        require(
            o.status == "pending"
            and o.expires > now()
            and o.amount > 0
            and not (await one(d, users, users.c.id == o.uid)).blocked
        )
        require(
            not await count(
                d,
                events,
                events.c.oid == o.id,
                events.c.event == "precheckout",
                events.c.created > now() - 120,
            )
        )
        await add(d, events, oid=o.id, event="precheckout")


async def reconcile(d, o):
    if (
        o.status not in ("pending", "expired")
        or o.method not in adapters
        or o.method == "stars"
        or not o.provider_id
    ):
        return
    status, fee = await adapters[o.method].check(o)
    if status == "paid":
        from .integrations.payments import amount

        await paid(d, o, o.method + ":" + o.provider_id, amount(o), o.currency, fee)
    elif status in ("cancelled", "expired"):
        await cancel(d, o, status)


async def cancel(d, o, status):
    await edit(d, orders, o.id, status=status)
    await add(d, events, oid=o.id, event=status)
    await d.execute(delete(uses).where(uses.c.oid == o.id))


async def refresh_subscription(d, s):
    """Update a locked subscription from the provider's current record."""
    v = await hexapi.info(s.remote)
    if v.get("subscription_id") != s.remote:
        raise ProviderError("invalid_response")
    values = subvalues(v, remote=s.remote)
    if v.get("plan_uuid"):
        tariff = await one(d, tariffs, tariffs.c.plan == v["plan_uuid"])
        if tariff:
            values["tid"] = tariff.id
    await edit(d, subs, s.id, **values)
    return values


def subvalues(v, *, remote=None):
    if (
        not isinstance(v, dict)
        or (remote is not None and v.get("subscription_id") != remote)
        or not isinstance(v.get("status"), str)
        or not v["status"]
        or type(v.get("devices")) is not int
        or not 0 <= v["devices"] < 2**63
    ):
        raise ProviderError("invalid_response")
    try:
        until = datetime.fromisoformat(v["end_date"])
        if until.utcoffset() is None or until.year < 1970 or until.year > 9998:
            raise ValueError()
    except (ValueError, KeyError, TypeError, OverflowError):
        raise ProviderError("invalid_response") from None
    for field in ("traffic_limit_bytes", "traffic_used_bytes"):
        value = v.get(field)
        if value is not None and (type(value) is not int or not 0 <= value < 2**63):
            raise ProviderError("invalid_response")
    link = v.get("subscription_url")
    if link:
        from backend.connect import https_url

        if not isinstance(link, str) or not https_url(link):
            raise ProviderError("invalid_response")
    return dict(
        status=v["status"],
        transition=v.get("device_enrollment") == "transition_pending",
        end=int(until.timestamp()),
        devices=v["devices"],
        synced=now(),
        **(
            {"traffic_cap": v["traffic_limit_bytes"] or 0}
            if "traffic_limit_bytes" in v
            else {}
        ),
        **({"link": seal(link)} if link else {}),
        **(
            {"used": v["traffic_used_bytes"]}
            if v.get("traffic_used_bytes") is not None
            else {}
        ),
    )


async def refund_wallet_order(d, o):
    """Reverse only the exact persisted RUB debit, after verified provider failure."""
    from .wallet import display

    require(o.status == "paid" and o.method == "wallet" and o.currency == "RUB")
    entry = await one(d, wallet_entries, wallet_entries.c.ref == "order:" + o.ref)
    payment = await one(d, payments, payments.c.oid == o.id)
    require(
        o.amount > 0
        and entry
        and entry.uid == o.uid
        and entry.amount == -o.amount
        and payment
        and payment.amount == o.amount
        and payment.currency == "RUB"
        and payment.charge == "wallet:" + o.ref,
        "Исходное списание не подтверждено. Нужна ручная сверка.",
        409,
    )
    await add(d, wallet_entries, uid=o.uid, amount=o.amount, ref="refund:" + o.ref)
    await edit(d, orders, o.id, status="refunded")
    await add(d, events, oid=o.id, event="refund")
    await notify(
        d,
        o.uid,
        f"refund:order:{o.id}",
        f"Не удалось выдать подписку. Возвращено на баланс · {display(o.amount, None)}",
    )


async def refund_on_confirmed_failure(d, o, error):
    if o.method != "wallet" or error.code not in {
        "insufficient_balance",
        "max_charge_exceeded",
        "unsupported_for_product",
        "subscription_frozen",
        "trial_not_renewable",
        "subscription_not_found",
        "plan_not_found",
        "special_plan_not_renewable",
        "managed_devices_required",
    }:
        return False
    try:
        result = await hexapi.operation(o.ref)
    except ProviderError as lookup_error:
        if lookup_error.code == "operation_not_found":
            return False
        raise
    op = result.get("operation") or {}
    if op.get("custom_id") != o.ref or op.get("status") != "failed":
        return False
    await refund_wallet_order(d, o)
    return True


async def fulfill(d, o):
    if o.status != "paid":
        return
    if o.snapshot.get("gift"):
        require(o.snapshot.get("recipient") and o.snapshot.get("vpn_request"))
    if o.renew:
        await owned(d, o.uid, o.renew, True)
    if sandbox() and now() - o.snapshot.get("accepted", o.created) >= 7 * 86400:
        raise ProviderError("sandbox_history_expired", 3600)
    try:
        v = await hexapi.issue(o)
    except ProviderError as error:
        if await refund_on_confirmed_failure(d, o, error):
            return
        raise
    sid = v["subscription_id"]
    if o.renew:
        require(sid == o.snapshot["remote"])
        await edit(d, subs, o.renew, **subvalues(v))
    recipient = o.snapshot.get("recipient", o.uid)
    i = o.renew or await add(
        d, subs, uid=recipient, tid=o.tid, remote=sid, **subvalues(v)
    )
    actual = v.get("_charge", o.cost)
    require(type(actual) is int and 0 <= actual <= o.cost)
    await edit(d, orders, o.id, status="issued", issued=i, cost=actual)
    if "_charge" in v:
        await add(
            d,
            events,
            oid=o.id,
            event="vpn_charge",
            detail=json.dumps(
                dict(charged_minor=actual, balance_after_minor=v.get("_balance"))
            ),
        )
    await add(d, events, oid=o.id, event="issued")
    await notify(
        d,
        recipient,
        "issue:" + o.ref,
        "Подписка "
        + ("продлена" if o.renew else "активирована")
        + (
            ". Завершите переход на новую сеть в разделе устройств."
            if v.get("device_enrollment") == "transition_pending"
            else ". Можно подключать устройства."
        ),
    )
    if o.snapshot.get("trial"):
        from .operations import emit

        await emit(d, o.uid, f"trial:{o.id}", "Активирован пробный период")
    if o.snapshot["extra"]:
        await enqueue(d, "extra", o.id)
    if o.amount:
        await enqueue(d, "reward", o.id)


async def reward(d, o):
    r = await one(d, refs, refs.c.uid == o.uid)
    cfg = await setting(d, "referral")
    payment = await one(d, payments, payments.c.oid == o.id)
    if (
        not r
        or not cfg
        or not o.amount
        or not payment
        or (cfg.get("on_deposit") and o.method == "wallet")
    ):
        return
    parent = await one(d, users, users.c.id == r.parent, lock=True)
    if parent.blocked or await count(d, rewards, rewards.c.oid == o.id):
        return
    if (
        cfg.get("limit")
        and await count(d, rewards, rewards.c.uid == r.parent) >= cfg["limit"]
    ):
        return
    first = not await count(
        d,
        payments.join(orders),
        orders.c.uid == o.uid,
        orders.c.tid.is_not(None),
        payments.c.id < payment.id,
    )
    bonus = (
        cfg.get("fixed", 0)
        + (cfg.get("first", 0) if first else 0)
        + (cfg.get("renew", 0) if o.renew else 0)
    )
    rub_kopecks = 0
    if cfg.get("currency") == o.currency:
        percentage = o.amount * percent(cfg) // 100
        if o.currency == "RUB":
            # Never convert Stars, crypto, fixed points or pre-migration bonuses.
            if (
                o.status == "issued"
                and payment.currency == "RUB"
                and payment.amount == o.amount
            ):
                rub_kopecks = percentage
        else:
            bonus += percentage
    if bonus or rub_kopecks:
        i = await add(
            d,
            rewards,
            uid=r.parent,
            oid=o.id,
            amount=bonus,
            rub_kopecks=rub_kopecks,
            release=now() + 86400 * cfg.get("hold", 0),
        )
        await enqueue(d, "release", i, due=now() + 86400 * cfg.get("hold", 0))


async def credit(d, uid, n, reason):
    await d.execute(
        update(users).where(users.c.id == uid).values(bonus=users.c.bonus + n)
    )
    await add(d, ledger, uid=uid, amount=n, reason=reason)
