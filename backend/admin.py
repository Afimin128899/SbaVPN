from decimal import ROUND_HALF_UP, Decimal
from uuid import uuid4

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import String, cast, delete, func, or_, select

from backend.channel import router as channel_router
from backend.core import (
    add,
    cache,
    count,
    edit,
    notify,
    now,
    one,
    require,
    rows,
    setting,
)
from backend.integrations.hexpartners import hexapi
from backend.integrations.payments import currencies
from backend.metrics import overview
from backend.referrals import review_payout
from backend.sales import checkout, credit, methods, refresh_subscription
from backend.schema import (
    admins,
    assets,
    audit,
    casts,
    deliveries,
    events,
    jobs,
    ledger,
    logs,
    orders,
    payments,
    payouts,
    promos,
    providers,
    refs,
    rewards,
    roles,
    sessions,
    settings,
    subs,
    tariffs,
    tickets,
    users,
    uses,
)

from .analytics_admin import router as analytics_router
from .assets import files, valid
from .auth import A, D
from .backup import KIND, allowed, request_export
from .bot_editor import editor
from .schema import devices, fund_rewards, topups, traffic_sales, wallet_entries
from .security import admin_step_up, security_notice, sensitive_action
from .site_pricing import SitePricing, payment_status, publish_prices
from .wallet import current_rate, review

panel = APIRouter()
panel.include_router(analytics_router)
panel.include_router(channel_router)
tables = [
    fund_rewards,
    topups,
    wallet_entries,
    users,
    subs,
    tariffs,
    orders,
    payments,
    payouts,
    events,
    providers,
    refs,
    rewards,
    promos,
    uses,
    ledger,
    tickets,
    casts,
    deliveries,
    admins,
    roles,
    audit,
    logs,
    settings,
    assets,
    jobs,
]
resources = {t.name: t for t in tables}


class ExportRequest(BaseModel):
    otp: str = Field(pattern="^[0-9]{6}$")
    model_config = {"extra": "forbid"}


@panel.post("/backup")
async def backup_request(b: ExportRequest, d=D, u=A):
    return await request_export(d, u.id, b.otp)


@panel.post("/site-prices")
async def site_prices(
    policy: SitePricing, req: Request, preview: bool = True, d=D, u=A
):
    if not preview:
        await admin_step_up(u.id, req.headers.get("x-sba-otp", ""), "site-prices")
    result = await publish_prices(d, u.id, policy, preview=preview)
    if not preview:
        await security_notice(d, u.id, "Публикация цен сайта")
    return result


@panel.get("/traffic-prices")
async def traffic_prices(d=D, u=A):
    from .traffic import catalog

    return await catalog(d)


@panel.get("/activity")
async def activity(days: int = 7, kind: str = "", q: str = "", page: int = 0, d=D, u=A):
    from .activity import report

    return await report(d, days, kind, q, page)


async def telegram_payments(d):
    from backend.funding import STAR_KOPECKS, funding_options, stars_available
    from backend.wallet import minimum_rub, operators

    mode = await setting(d, "rub_catalog")
    active = mode.get("enabled") is True
    enabled = active and mode.get("bot") is True
    wallet = "wallet" in await methods(d, "site")
    priced = await count(
        d,
        tariffs,
        tariffs.c.enabled,
        ~tariffs.c.trial,
        tariffs.c.prices["wallet"].as_integer() > 0,
    )
    options = await funding_options(d) if wallet else []
    if wallet and await stars_available(d):
        options.append("stars")
    if await operators(d, 0):
        options.append("sbp_link")
        if (await setting(d, "funding")).get("manual_crypto", True):
            options.append("crypto")
    return dict(
        enabled=enabled,
        rub_catalog=active,
        wallet=wallet,
        plans=priced,
        methods=options,
        minimum=await minimum_rub(d),
        star_rate=STAR_KOPECKS,
    )


@panel.get("/dashboard")
async def stats(d=D, u=A):
    n = await count(d, users)
    buyers = await d.scalar(
        select(func.count(func.distinct(orders.c.uid)))
        .select_from(orders.join(payments))
        .where(orders.c.tid.is_not(None), orders.c.status != "refunded")
    )
    sales = await rows(
        d,
        select(
            payments.c.currency,
            func.count().label("sales"),
            func.sum(payments.c.amount).label("gross"),
            func.sum(payments.c.fee).label("fees"),
            func.count(payments.c.fee).label("known_fees"),
            func.sum(orders.c.cost).label("cost_usd_cent"),
        )
        .join(orders)
        .where(orders.c.tid.is_not(None), orders.c.status != "refunded")
        .group_by(payments.c.currency),
    )
    n_add, amount, cost = (
        await d.execute(
            select(
                func.count(),
                func.sum(traffic_sales.c.amount),
                func.sum(traffic_sales.c.cost),
            ).where(traffic_sales.c.status == "issued")
        )
    ).one()
    if n_add:
        rub = next((x for x in sales if x["currency"] == "RUB"), None)
        if rub is None:
            rub = dict(
                currency="RUB", gross=0, cost_usd_cent=0, sales=0, known_fees=0, fees=0
            )
            sales.append(rub)
        rub["gross"] += amount
        rub["cost_usd_cent"] += cost
        rub["sales"] += n_add
        rub["known_fees"] += n_add
        rub["fees"] = rub["fees"] or 0
    rates = await setting(d, "rates")
    fx = await current_rate()
    deposit = await cache.get("balance")
    for row in sales:
        rate = rates.get(row["currency"])
        if row["currency"] == "USD":
            rate = 100
        if row["currency"] == "RUB" and fx:
            rate = Decimal(fx["rate"]) * 100
        row["profit_minor"] = (
            int(
                row["gross"]
                - row["fees"]
                - (Decimal(row["cost_usd_cent"]) * rate / 100).quantize(
                    Decimal("1"), rounding=ROUND_HALF_UP
                )
            )
            if rate and row["known_fees"] == row["sales"]
            else None
        )
    latest = (
        (
            await d.execute(
                select(jobs)
                .where(jobs.c.kind == KIND, jobs.c.target == u.id)
                .order_by(jobs.c.id.desc())
                .limit(1)
            )
        )
        .mappings()
        .first()
    )
    return dict(
        backup=dict(
            enabled=allowed(u.tg),
            tg=str(u.tg),
            state=(latest.error or ("sent" if latest.done else "queued"))
            if latest
            else "",
            time=latest.created if latest else 0,
        ),
        referral=await setting(d, "referral"),
        offer_settings=await setting(d, "offer_settings"),
        funding=await setting(d, "funding"),
        site_payments=await payment_status(d),
        telegram_payments=await telegram_payments(d),
        today=await overview(d),
        pending_sbp=await count(d, topups, topups.c.status == "pending"),
        users=n,
        new24h=await count(d, users, users.c.created >= now() - 86400),
        conversion_bp=10000 * buyers // max(1, n),
        active=await count(d, subs, subs.c.status == "active", subs.c.end > now()),
        expired=await count(d, subs, subs.c.status == "expired"),
        sales=sales,
        errors=await count(d, logs, logs.c.created > now() - 86400),
        pending=await count(d, jobs, ~jobs.c.done),
        worker=await cache.get("worker"),
        scheduler=await cache.get("scheduler"),
        balance=(
            deposit
            + " $"
            + (f" (≈ {Decimal(deposit) * Decimal(fx['rate']):.2f} ₽)" if fx else "")
        )
        if deposit
        else None,
        usd_rub=(fx["rate"] + " ₽ · " + fx["date"]) if fx else None,
        files=sorted(files),
        resources=list(resources),
    )


@panel.get("/problems")
async def problems(d=D, u=A):
    from .operations import problems as pending

    return await pending(d)


@panel.get("/customer/{uid}")
async def customer(uid: int, d=D, u=A):
    from .wallet import balance

    user = await one(d, users, users.c.id == uid)
    require(user and uid > 0, "Клиент не найден", 404)
    return dict(
        name=user.name,
        tg=user.tg,
        blocked=user.blocked,
        balance=await balance(d, uid),
        subscriptions=await listing(subs.name, uid=uid, d=d, u=u),
        orders=await listing(orders.name, uid=uid, d=d, u=u),
        topups=await listing(topups.name, uid=uid, d=d, u=u),
        tickets=await listing(tickets.name, uid=uid, d=d, u=u),
        devices=await rows(
            d,
            select(devices.c.name, devices.c.sid)
            .join(subs)
            .where(subs.c.uid == uid)
            .limit(100),
        ),
    )


panel.include_router(editor)


@panel.get("/{name}")
async def listing(
    name: str,
    page: int = 0,
    q: str = "",
    sort: str = "id",
    asc: bool = False,
    uid: int = 0,
    status: str = "",
    d=D,
    u=A,
):
    require(name in resources and 0 <= page <= 100000)
    t = resources[name]
    cols = [
        col
        for col in t.c
        if col.name not in ("password", "otp", "link", "url", "snapshot", "invoice")
    ]
    if t is topups:
        cols.append((topups.c.invoice != "").label("invoice_ready"))
    require(sort in {col.name for col in cols})
    query = select(*cols)
    if t is settings:
        # Uploaded editor media is accessed per screen, not shipped in the generic export.
        query = query.where(~t.c.key.startswith("bot_screen:", autoescape=True))
    if uid and "uid" in t.c:
        query = query.where(t.c.uid == uid)
    if status and "status" in t.c:
        query = query.where(t.c.status == status)
    if q:
        query = query.where(
            or_(*(cast(col, String).ilike("%" + q[:64] + "%") for col in cols))
        )
    page_size = 100 if t is users else 50
    return await rows(
        d,
        query.order_by(t.c[sort].asc() if asc else t.c[sort].desc())
        .limit(page_size)
        .offset(page * page_size),
    )


class Plan(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    description: str = ""
    plan: str
    days: int = Field(ge=0)
    devices: int = Field(gt=0)
    traffic: int = Field(0, ge=0)
    cost: int = Field(ge=0)
    discount: int = Field(0, ge=0, le=99)
    position: int = 0
    enabled: bool = False
    trial: bool = False
    prices: dict[str, int]


class Promo(BaseModel):
    code: str = Field(pattern="^[A-Za-z0-9_-]{1,48}$")
    percent: int = Field(0, ge=0, le=100)
    fixed: int = Field(0, ge=0)
    currency: str = ""
    extra: int = 0
    quota: int = Field(1, gt=0)
    expires: int = 0
    tid: int | None = None
    uid: int | None = None
    enabled: bool = True
    public: bool = False


class Cast(BaseModel):
    body: str = Field(min_length=1, max_length=900)
    segment: str = Field(pattern="^(all|active|inactive|ids:[0-9,]+)$")
    send_at: int = 0
    image: str = ""
    button: str = ""
    url: str = ""


class Action(BaseModel):
    id: int = 0
    data: dict = {}


@panel.post("/action/{op}")
async def act(op: str, b: Action, req: Request, d=D, u=A):
    if sensitive_action(op, b.data):
        await admin_step_up(u.id, req.headers.get("x-sba-otp", ""), op)
        await security_notice(d, u.id, "Операция " + op, str(b.id))
    return await apply_action(op, b, d, u)


async def apply_action(op: str, b: Action, d, u):
    i, v = b.id, b.data
    await add(d, audit, uid=u.id, action=op, target=str(i))
    if op == "offer_settings":
        require(set(v) == {"enabled"} and type(v["enabled"]) is bool)
        current = await one(d, settings, settings.c.key == "offer_settings", lock=True)
        if current:
            await edit(d, settings, current.id, value=v)
        else:
            await add(d, settings, key="offer_settings", value=v)
        return {"enabled": v["enabled"]}
    if op == "personal_offer":
        from .offers import issue

        require(set(v) <= {"percent"})
        offer = await issue(d, i, v.get("percent"))
        await notify(d, i, f"personal-offer:{offer.id}",
                     f"Для вас персональная скидка {offer.percent}% на подписку SbaVPN. Действует 24 часа. Специальная цена будет показана перед оплатой.")
        return {"id": offer.id, "percent": offer.percent, "expires": offer.expires}
    if op == "resolve":
        from .operations import resolve

        return await resolve(
            d, v.get("kind"), i, v.get("action"), str(v.get("reference", ""))
        )
    if op in ("payout_paid", "payout_reject"):
        return await review_payout(d, u.id, i, op == "payout_paid")
    if op in ("issue_crypto", "issue_invoice"):
        from .wallet import issue_invoice

        await issue_invoice(d, u.id, i, v.get("url"))
        return {"id": i}
    if op in ("approve_sbp", "reject_sbp"):
        return await review(
            d,
            u.id,
            i,
            op == "approve_sbp",
            str(v.get("bank_ref", "")),
            str(v.get("comment", "")),
        )
    if op == "telegram_rub":
        require(
            set(v) == {"enabled", "previous"}
            and all(type(x) is bool for x in v.values())
        )
        current = await one(d, settings, settings.c.key == "rub_catalog", lock=True)
        mode = await telegram_payments(d)
        require(
            mode["enabled"] == v["previous"],
            "Настройки изменились. Обновите панель.",
            409,
        )
        if v["enabled"]:
            require(
                mode["wallet"] and mode["plans"],
                "Сначала включите рублёвый баланс и укажите цены в тарифах.",
                409,
            )
        cfg = {
            **(current.value if current else {}),
            "bot": v["enabled"],
            "enabled": v["enabled"] or mode["rub_catalog"],
        }
        if current:
            await edit(d, settings, current.id, value=cfg)
        else:
            await add(d, settings, key="rub_catalog", value=cfg)
        await add(d, audit, uid=u.id, action="rub_bot", target=str(v["enabled"]))
        return {"enabled": v["enabled"]}
    if op == "rub_price":
        t = await one(d, tariffs, tariffs.c.id == i, lock=True)
        require(t and not t.trial, "Выберите платный тариф")
        price = v.get("kopecks")
        require(
            type(price) is int
            and 0 < price <= 100000000
            and price * (100 - t.discount) >= 100,
            "Проверьте цену в рублях",
        )
        require(
            v.get("previous") == t.prices.get("wallet")
            and v.get("discount") == t.discount,
            "Тариф изменился. Обновите список.",
            409,
        )
        await edit(d, tariffs, i, prices={**t.prices, "wallet": price})
    elif op in ("tariffs", "promo_codes"):
        table = resources[op]
        if table is tariffs:
            x = Plan(**v)
            require(
                all(
                    m in currencies
                    and 0 < p <= 10**15
                    and p * (100 - x.discount) >= 100
                    for m, p in x.prices.items()
                )
            )
            require(not x.trial or (x.days > 0 and x.cost == 0))
            if i:
                old = await one(d, tariffs, tariffs.c.id == i)
                require(
                    old
                    and old.plan == x.plan
                    and old.trial == x.trial
                    and bool(old.days) == bool(x.days)
                )
        else:
            x = Promo(**v)
            x.code = x.code.upper()
            require(x.extra == 0 or 3 <= x.extra <= 360)
            require(not x.fixed or x.currency in currencies.values())
        if i:
            await edit(d, table, i, **x.model_dump())
        else:
            i = await add(d, table, **x.model_dump())
    elif op == "import":
        await import_catalog(d)
    elif op in ("block", "unblock"):
        require(i != u.id)
        await edit(d, users, i, blocked=op == "block")
        await d.execute(delete(sessions).where(sessions.c.uid == i))
    elif op == "grant":
        return await checkout(
            d, i, int(v["tid"]), "free", "admin", renew=v.get("renew"), manual=True
        )
    elif op == "credit":
        await credit(d, i, int(v["amount"]), "admin")
    elif op == "notify":
        await notify(d, i, str(uuid4()), v["body"][:3000])
    elif op in ("freeze", "unfreeze", "sync"):
        s = await one(d, subs, subs.c.id == i, lock=True)
        if op != "sync":
            await hexapi.change(s.remote, op)
        await refresh_subscription(d, s)
    elif op == "broadcast":
        x = Cast(**v)
        require(
            (not x.image or x.image in files)
            and (not x.button or x.url.startswith("https://"))
        )
        i = await add(d, casts, **x.model_dump())
    elif op == "cancel":
        await edit(d, casts, i, cancelled=True)
    elif op == "retry":
        j = await one(d, jobs, jobs.c.id == i, lock=True)
        require(j and not j.done)
        await edit(d, jobs, i, due=now())
    elif op == "admin":
        a = await one(d, admins, admins.c.id == i, admins.c.uid != u.id, lock=True)
        role = await one(d, roles, roles.c.id == int(v["role_id"]))
        require(a and role and role.role in ("owner", "support"))
        require(type(v.get("enabled")) is bool)
        await edit(d, admins, i, enabled=v["enabled"], role_id=role.id)
        await d.execute(
            delete(sessions).where(
                sessions.c.uid == a.uid, sessions.c.channel == "admin"
            )
        )
    elif op == "provider":
        require(v["name"] in currencies)
        p = await one(d, providers, providers.c.name == v["name"])
        if p:
            await edit(d, providers, p.id, enabled=bool(v["enabled"]))
        else:
            await add(d, providers, name=v["name"], enabled=bool(v["enabled"]))
    elif op == "image":
        require(
            valid(v["section"], v["file"]),
            "Для раздела выберите широкоформатный баннер",
        )
        a = await one(d, assets, assets.c.section == v["section"])
        if a:
            await edit(d, assets, a.id, file=v["file"])
        else:
            await add(d, assets, section=v["section"], file=v["file"])
    elif op in ("rates", "content", "referral", "funding", "traffic_prices"):
        if op == "traffic_prices":
            import re

            require(
                all(
                    re.fullmatch(r"(term|lifetime)_[1-9][0-9]{0,8}", k)
                    and type(n) is int
                    and 0 <= n <= 100000
                    for k, n in v.items()
                )
            )
        if op == "funding":
            require(
                set(v) <= {"minimum_rub", "manual_crypto"}
                and type(v.get("manual_crypto", True)) is bool
                and type(v.get("minimum_rub")) is int
                and 10 <= v["minimum_rub"] <= 100000,
                "Минимум от 10 до 100 000 ₽",
            )
        if op == "referral":
            require(type(v.get("on_deposit", False)) is bool)
            for k, upper in {
                "deposit_percent": 100,
                "welcome_rub": 100000,
                "inviter_rub": 100000,
                "threshold_rub": 100000,
                "payout_rub": 10000000,
            }.items():
                require(
                    type(v.get(k, 0)) is int
                    and (500 if k == "payout_rub" else 0)
                    <= v.get(k, 500 if k == "payout_rub" else 0)
                    <= upper,
                    "Проверьте условия наград и минимальную выплату от 500 ₽",
                )
            require(
                isinstance(v.get("currency", ""), str)
                and (not v.get("percent") or v.get("currency") in currencies.values()),
                "Укажите валюту для реферального процента",
            )
        if op != "content":
            require(
                all(
                    type(n) is int and 0 <= n <= 10**15
                    for k, n in v.items()
                    if k != "currency"
                    and not (op == "funding" and k == "manual_crypto")
                    and not (op == "referral" and k == "on_deposit")
                )
                and v.get("percent", 0) <= 100
                and v.get("hold", 0) <= 365
            )
        else:
            require(all(isinstance(n, str) for n in v.values()))
        a = await one(d, settings, settings.c.key == op)
        if a:
            if op == "traffic_prices":
                v = {**a.value, **v}
            await edit(d, settings, a.id, value=v)
        else:
            await add(d, settings, key=op, value=v)
    else:
        raise HTTPException(404)
    return {"id": i}


async def import_catalog(d, *, reprice=False, trial_only=False):
    """Import drafts; only return plans still matching current supplier terms."""
    data = await hexapi.plans()
    trial = data.get("trial") or {}
    available = []
    lifetime = data.get("lifetime") or {}
    offers = [trial] if trial.get("available") else []
    if not trial_only:
        offers = (
            data["plans"] + offers + ([lifetime] if lifetime.get("available") else [])
        )
    for p in offers:
        free = p is trial
        if p is not lifetime and not free and not p["managed_devices_available"]:
            continue
        terms = dict(
            plan=p["plan_uuid"],
            days=0 if p is lifetime else p["days"],
            devices=p["devices"],
            cost=p.get("price_minor", 0) if free else p["price_minor"],
            traffic=p["limited_traffic_bytes"]
            if p is lifetime
            else p.get("traffic_limit_bytes") or 0,
            trial=free,
        )
        t = await one(d, tariffs, tariffs.c.plan == terms["plan"])
        if not t:
            i = await add(
                d,
                tariffs,
                name=p.get("name") or ("Пробный период" if free else "VPN"),
                **terms,
            )
            t = await one(d, tariffs, tariffs.c.id == i)
        if (
            p is lifetime
            and not t.days
            and not t.trial
            and (
                (not t.enabled and not t.prices)
                or (
                    reprice
                    and t.enabled
                    and not t.discount
                    and set(t.prices) == {"stars"}
                    and t.devices == terms["devices"]
                    and t.traffic == terms["traffic"]
                )
            )
        ):
            if t.enabled:
                # The CLI updates the cap and Stars together after locking the row.
                available.append(dict(t, quoted_cost=terms["cost"]))
                continue
            await edit(d, tariffs, t.id, **terms)
            t = await one(d, tariffs, tariffs.c.id == t.id)
        if all(t[k] == v for k, v in terms.items()) and (not free or t.cost == 0):
            available.append(dict(t))
    return available
