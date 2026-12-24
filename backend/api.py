import base64
import hmac
import io
import json
from typing import Literal

from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.responses import JSONResponse
from PIL import Image
from pydantic import BaseModel, Field
from sqlalchemy import select

from backend.access import access_open, recent_notices, subscription_state
from backend.core import (
    add,
    cache,
    count,
    db,
    edit,
    enqueue,
    env,
    notify,
    now,
    one,
    require,
    reveal,
    rows,
    setting,
)
from backend.devices import list_devices, remove_device
from backend.diagnostics import refresh_status
from backend.funding import (
    STAR_KOPECKS,
    credits,
    funding,
    funding_options,
    stars_available,
)
from backend.integrations.hexpartners import ProviderError, hexapi, sandbox
from backend.integrations.payments import adapters, verify_callback
from backend.referrals import referral_info, request_payout, statistics
from backend.sales import (
    catalog,
    checkout,
    gift_link,
    methods,
    owned,
    reconcile,
    restore_subscriptions,
    used_trials,
)
from backend.schema import (
    logs,
    messages,
    orders,
    payouts,
    promos,
    purchases_after_topup,
    refs,
    subs,
    tariffs,
    tickets,
    topups,
    users,
    uses,
)
from backend.wallet import (
    cancel_request,
    minimum_rub,
    operators,
    request_topup,
    summary,
)

from .admin import panel
from .assets import manifest
from .auth import A, D, U, router
from .connect import profile_links
from .connect import router as connect_router

app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
app.include_router(router, prefix="/api")
app.include_router(connect_router)
app.include_router(panel, prefix="/api/admin")


@app.middleware("http")
async def guard(req: Request, call_next):
    try:
        if req.method not in ("GET", "HEAD") and not req.url.path.startswith(
            "/api/hooks/"
        ):
            if req.headers.get("x-sba") not in (
                "site",
                "admin",
                "mini",
            ) or req.headers.get("origin") != "https://" + env("DOMAIN"):
                return Response(status_code=403)
        if req.url.path != "/api/health":
            key = f"http:{req.headers.get('x-real-ip', req.client.host)}:{now() // 60}"
            if await cache.incr(key) == 1:
                await cache.expire(key, 70)
            if int(await cache.get(key) or 0) > 180:
                return Response(status_code=429)
        r = await call_next(req)
        r.headers["Cache-Control"] = "no-store"
        return r
    except Exception as e:
        print("api", type(e).__name__, flush=True)
        return JSONResponse({"detail": "Временная ошибка сервиса"}, 503)


@app.exception_handler(ProviderError)
async def provider_error(req, exc):
    async with db.begin() as d:
        await add(d, logs, action="supplier", error=exc.code)
    return JSONResponse(
        {"detail": exc.public},
        429 if exc.code == "rate_limited" else 503,
        headers={"Retry-After": str(exc.delay)},
    )


from fastapi.exceptions import RequestValidationError
from pydantic import ValidationError


@app.exception_handler(ValidationError)
@app.exception_handler(RequestValidationError)
async def invalid(req, exc):
    return JSONResponse({"detail": "Проверьте поля формы"}, 422)


@app.get("/api/health")
async def health(d=D):
    await d.scalar(select(users.c.id).limit(1))
    return {"ok": await cache.ping()}


@app.get("/api/public")
async def public(req: Request, d=D):
    return dict(
        bot=env("BOT_USERNAME"),
        support=env("SUPPORT_USERNAME"),
        news=env("NEWS_CHANNEL"),
        images=await manifest(d),
        tariffs=await catalog(d, req.headers.get("x-sba")),
        content=await setting(d, "content"),
    )


@app.get("/api/network")
async def network():
    v = await hexapi.network()
    return {
        k: v.get(k)
        for k in (
            "available",
            "status",
            "servers_total",
            "servers_up",
            "countries_total",
            "synced_at",
        )
    }


async def profile(d, u):
    plans = await rows(
        d,
        select(
            subs.c.id,
            subs.c.tid,
            subs.c.created,
            subs.c.status,
            subs.c.end,
            subs.c.devices,
            subs.c.used,
            subs.c.traffic_cap,
            subs.c.renew_terms,
            subs.c.link,
            subs.c.transition,
            tariffs.c.name,
            tariffs.c.trial,
            tariffs.c.days,
            tariffs.c.traffic,
        )
        .join(tariffs)
        .where(subs.c.uid == u.id)
        .order_by(subs.c.id.desc())
        .limit(100),
    )
    notices = await recent_notices(plans)
    stamp = now()
    for s in plans:
        s["status"] = subscription_state(s["status"], s["end"], s["days"], stamp)
        s["auto_limit"] = s.pop("renew_terms").get("limit", 0)
        s["traffic"] = s.pop("traffic_cap") or s["traffic"]
        encrypted = s.pop("link")
        can_connect = encrypted and access_open(s["status"], s["end"], stamp)
        s["link"], s["connect_page"] = (
            profile_links(s["id"], encrypted) if can_connect else ("", "")
        )
        s["access_notice"] = notices.get(s["id"], "") if can_connect else ""
    requests = await rows(
        d,
        select(
            topups.c.id,
            topups.c.amount,
            topups.c.created,
            topups.c.status,
            topups.c.comment,
            topups.c.invoice,
            topups.c.method,
        )
        .where(topups.c.uid == u.id, topups.c.method.in_(["sbp", "sbp_link", "crypto"]))
        .order_by(topups.c.id.desc())
        .limit(20),
    )
    can_pay = u.channel == "site" or (
        u.channel == "mini" and bool(await methods(d, "rub_chat"))
    )
    sbp_enabled = can_pay and bool(await operators(d, u.id))
    for req in requests:
        encrypted = req.pop("invoice")
        req["url"] = (
            reveal(encrypted)
            if can_pay and encrypted and req["status"] == "pending"
            else ""
        )
    online = await funding_options(d) if can_pay else []
    if can_pay and u.channel == "mini" and await stars_available(d):
        online.append("stars")
    return dict(
        user=dict(u),
        server_time=stamp,
        wallet=await summary(d, u.id),
        credits=await credits(d, u.id),
        funding=online,
        star_rate=STAR_KOPECKS,
        can_pay=can_pay,
        sbp_enabled=sbp_enabled,
        manual_crypto=sbp_enabled
        and (await setting(d, "funding")).get("manual_crypto", True),
        sbp=env("SBP_INSTRUCTIONS")
        if can_pay
        and any(t["method"] == "sbp" and t["status"] == "pending" for t in requests)
        else "",
        topups=requests,
        subscriptions=plans,
        used_trials=await used_trials(d, u.id),
        referral={**await referral_info(d, u.id), "stats": await statistics(d, u.id)},
        invited=await count(d, refs, refs.c.parent == u.id),
        ref="https://t.me/" + env("BOT_USERNAME") + "?start=ref_" + u.invite,
        orders=await rows(
            d,
            select(
                orders.c.id,
                orders.c.ref,
                orders.c.status,
                orders.c.amount,
                orders.c.currency,
                orders.c.created,
                orders.c.method,
            )
            .where(orders.c.uid == u.id, orders.c.status != "pending")
            .order_by(orders.c.id.desc())
            .limit(100),
        ),
        tickets=await rows(
            d,
            select(tickets)
            .where(tickets.c.uid == u.id)
            .order_by(tickets.c.id.desc())
            .limit(100),
        ),
        codes=list(
            await d.scalars(
                select(promos.c.code).where(
                    promos.c.enabled,
                    (promos.c.public | (promos.c.uid == u.id)),
                    (promos.c.uid.is_(None) | (promos.c.uid == u.id)),
                    (promos.c.expires == 0) | (promos.c.expires > now()),
                    ~promos.c.id.in_(select(uses.c.pid).where(uses.c.uid == u.id)),
                )
            )
        ),
    )


class PayoutRequest(BaseModel):
    method: str = Field(pattern="^(sbp|crypto)$")
    expected: int | None = Field(default=None, strict=True, ge=50000)
    model_config = {"extra": "forbid"}


@app.post("/api/payout")
async def payout(b: PayoutRequest, d=D, u=U):
    return await request_payout(d, u.id, b.method, b.expected)


@app.get("/api/me")
async def me(d=D, u=U):
    return await profile(d, u)


@app.post("/api/preferences")
async def prefs(
    alerts: bool | None = None,
    marketing: bool | None = None,
    traffic_alerts: bool | None = None,
    access_alerts: bool | None = None,
    d=D,
    u=U,
):
    flags = dict(
        alerts=alerts,
        marketing=marketing,
        traffic_alerts=traffic_alerts,
        access_alerts=access_alerts,
    )
    updates = {key: value for key, value in flags.items() if value is not None}
    require(updates, "Выберите уведомление")
    await edit(d, users, u.id, **updates)
    return updates


class RenewConsent(BaseModel):
    limit: int = Field(strict=True, ge=0, le=100000000)
    tid: int


@app.post("/api/auto-renew/{sid}")
async def auto_renew(sid: int, b: RenewConsent, d=D, u=U):
    from .automatic import configure

    require(
        u.channel in ("site", "mini")
        and (not b.limit or u.channel == "site" or await methods(d, "rub_chat"))
    )
    return await configure(d, u.id, sid, b.limit, b.tid)


class Topup(BaseModel):
    method: Literal["sbp_link", "crypto"] = "sbp_link"
    intent: str = Field("", max_length=32)
    amount: int = Field(strict=True, ge=100, le=10000000)


@app.post("/api/topups")
async def create_topup(b: Topup, d=D, u=U):
    require(
        u.channel == "site" or (u.channel == "mini" and await methods(d, "rub_chat")),
        "Пополнение отключено",
        403,
    )
    return {"id": await request_topup(d, u.id, b.amount, b.method, b.intent)}


async def purchase_progress(d, uid, source):
    task = await one(
        d,
        purchases_after_topup,
        purchases_after_topup.c.uid == uid,
        purchases_after_topup.c.source == source,
    )
    if not task:
        return None
    if task.oid:
        result = await one(d, orders, orders.c.uid == uid, orders.c.id == task.oid)
        if result:
            return dict(
                status=result.status,
                ref=result.ref,
                issued=result.issued if result.status == "issued" else None,
            )
    return dict(status=task.status)


@app.get("/api/topups/{i}")
async def topup_status(i: int, d=D, u=U):
    require(u.channel in ("site", "mini") and 0 < i < 2**31, "Заявка не найдена", 404)
    item = await one(d, topups, topups.c.id == i, topups.c.uid == u.id)
    require(item, "Заявка не найдена", 404)
    allowed = u.channel == "site" or bool(await methods(d, "rub_chat"))
    source = ("crypto:" if item.method == "crypto" else "sbp:") + item.ref
    return dict(
        id=item.id,
        method=item.method,
        amount=item.amount,
        status=item.status,
        url=reveal(item.invoice)
        if allowed and item.status == "pending" and item.invoice
        else "",
        purchase=await purchase_progress(d, u.id, source)
        if item.status == "approved"
        else None,
    )


@app.post("/api/topups/{i}/cancel")
async def withdraw_request(i: int, d=D, u=U):
    await cancel_request(d, u.id, i)
    return {"ok": True}


@app.get("/api/traffic/{sid}")
async def traffic_options(sid: int, d=D, u=U):
    from .traffic import offers

    require(u.channel in ("site", "mini"), "Недоступно", 403)
    return await offers(d, u.id, sid, u.channel == "mini")


@app.post("/api/traffic/{quote}")
async def buy_traffic(quote: str, d=D, u=U):
    from .traffic import purchase

    require(u.channel in ("site", "mini"), "Недоступно", 403)
    return await purchase(d, u.id, quote, u.channel == "mini")


class Funding(BaseModel):
    intent: str = Field("", max_length=32)
    rub: int = Field(strict=True, ge=10, le=100000)
    method: str = Field(max_length=16)
    quote: str = Field("", max_length=64)


@app.post("/api/funding")
async def fund(b: Funding, d=D, u=U):
    require(
        u.channel == "site" or (u.channel == "mini" and await methods(d, "rub_chat")),
        "Пополнение отключено",
        403,
    )
    if b.method == "stars":
        require(u.channel == "mini" and await stars_available(d))
        n = (b.rub * 100 + STAR_KOPECKS - 1) // STAR_KOPECKS
        if not b.quote:
            minimum = await minimum_rub(d)
            max_rub = ((10000000 // STAR_KOPECKS) * STAR_KOPECKS) // 100
            require(minimum <= b.rub <= max_rub, f"Сумма от {minimum} до {max_rub} ₽")
            return dict(
                amount=n, currency="XTR", deposit=n * STAR_KOPECKS, quote=str(n)
            )
        require(b.quote == str(n))
        return await funding(d, u.id, "stars", n, bot=True, chat=True, intent=b.intent)
    return await funding(d, u.id, b.method, b.rub * 100, quote=b.quote, intent=b.intent)


class Buy(BaseModel):
    gift: bool = False
    quote: str = Field("", max_length=40)
    tid: int
    method: str
    code: str = Field("", max_length=64)
    renew: int | None = None


@app.post("/api/order")
async def order(b: Buy, preview: bool = False, d=D, u=U):
    require(u.channel != "admin")
    return await checkout(d, u.id, channel=u.channel, preview=preview, **b.model_dump())


@app.get("/api/order/{ref}")
async def status(ref: str, d=D, u=U):
    o = await one(d, orders, orders.c.uid == u.id, orders.c.ref == ref)
    require(o)
    return dict(
        gift_url=gift_link(o) if o.status == "gift" else None,
        status="gift_sent" if o.snapshot.get("recipient") and o.status != "refunded" else o.status,
        amount=o.amount,
        currency=o.currency,
        name=o.snapshot.get("name", ""),
        deposit=o.snapshot.get("deposit")
        if o.tid is None and (o.currency != "XTR" or o.snapshot.get("star_kopecks"))
        else None,
        purchase=await purchase_progress(d, u.id, "fund:" + o.ref)
        if o.status == "credited"
        else None,
        expires=o.expires,
        number=o.id,
        issued=o.issued
        if o.status == "issued" and not o.snapshot.get("gift")
        else None,
        method=o.method,
        url=o.url
        if o.status == "pending"
        and o.expires > now()
        and (
            (u.channel == "site" and o.method != "stars")
            or (
                u.channel == "mini"
                and (
                    o.method == "stars"
                    or o.tid is None
                    and await methods(d, "rub_chat")
                )
            )
        )
        else "",
    )


@app.post("/api/hooks/{kind}")
async def hook(kind: str, req: Request, d=D):
    raw = await req.body()
    if kind == "hex":
        ts = req.headers.get("x-webhook-timestamp", "")
        key = env("HEXPARTNERS_WEBHOOK_SECRET")
        require(
            key
            and ts.isascii()
            and ts.isdigit()
            and len(ts) <= 12
            and abs(now() - int(ts)) <= 300,
            "Неверная метка",
            401,
        )
        signature = (
            "sha256="
            + hmac.new(key.encode(), ts.encode() + b"." + raw, "sha256").hexdigest()
        )
        require(
            hmac.compare_digest(
                signature.encode(), req.headers.get("x-signature-v2", "").encode()
            ),
            "Неверная подпись",
            401,
        )
        try:
            event = json.loads(raw)
        except ValueError:
            raise HTTPException(400, "Некорректное событие") from None
        require(
            isinstance(event, dict)
            and isinstance(event.get("event"), str)
            and isinstance(event.get("event_id"), str)
            and 0 < len(event["event_id"]) <= 128
        )
        require(event.get("sandbox", False) is sandbox(), "Другая среда", 401)
        if event.get("source") == "test":
            return {"ok": True}
        event_key = ("hex:sb:" if sandbox() else "hex:") + event["event_id"]
        require(isinstance(event.get("subscription") or {}, dict))
        remote = (event.get("subscription") or {}).get("subscription_id")
        require(remote is None or isinstance(remote, str))
        if remote:
            s = await one(d, subs, subs.c.remote == remote)
            if s:
                await enqueue(d, "sync", s.id, event_key)
        elif event["event"] == "deposit.credited":
            await enqueue(d, "balance", 0, event_key)
        return {"ok": True}
    if kind == "crypto":
        adapters["ton"].verify(raw, req.headers.get("crypto-pay-api-signature", ""))
        pid = str(json.loads(raw)["payload"]["invoice_id"])
        ms = ["usdt", "ton"]
    elif kind in ("xrocket", "lave"):
        pid = verify_callback(kind, req.headers, raw)
        if not pid:
            return {"ok": True}
        ms = [kind]
    else:
        raise HTTPException(404)
    o = await one(
        d, orders, orders.c.provider_id == pid, orders.c.method.in_(ms), lock=True
    )
    if o and pid:
        await reconcile(d, o)
    return {"ok": True}


@app.post("/api/subscriptions/restore")
async def restore(d=D, u=U):
    return await restore_subscriptions(d, u)


@app.post("/api/sub/{sid}/{action}")
async def manage(sid: int, action: str, device: int = 0, d=D, u=U):
    s = await owned(d, u.id, sid, True)
    if action in ("devices", "remove", "invite", "confirm"):
        require(
            access_open(s.status, s.end, now()),
            "Подписка недоступна. Обновите её данные в разделе «Мои подписки».",
            409,
        )
    if action == "devices":
        return await list_devices(d, s)
    if action == "remove":
        require(not s.transition, "Сначала завершите переход на новую сеть.", 409)
        return await remove_device(d, s, device)
    if action == "invite":
        return {"url": (await hexapi.change(s.remote, "device-enrollment"))["url"]}
    elif action == "confirm":
        result = await hexapi.change(s.remote, "device-enrollment/confirm")
        if result.get("activated") is not True:
            return {"activated": False}
    else:
        require(action == "sync")
    await refresh_status(d, u, s, await one(d, tariffs, tariffs.c.id == s.tid))
    return {}


class Message(BaseModel):
    category: str = Field("Общее", max_length=80)
    body: str = Field(min_length=1, max_length=3000)
    image: str = Field("", max_length=2800000)
    ticket: int = 0


def photo(data):
    if not data:
        return None
    try:
        im = Image.open(
            io.BytesIO(base64.b64decode(data.split(",")[-1], validate=True))
        )
        require(im.width * im.height < 12000000)
        buf = io.BytesIO()
        im.convert("RGB").save(buf, "JPEG", quality=90)
        return buf.getvalue()
    except Exception:
        raise HTTPException(400, "Недопустимое изображение")


async def message(d, uid, b, staff=False):
    i = b.ticket
    if i:
        t = await one(d, tickets, tickets.c.id == i, lock=True)
        require(t and not t.closed and (staff or t.uid == uid))
    else:
        require(not staff)
        i = await add(d, tickets, uid=uid, category=b.category)
    mid = await add(d, messages, ticket=i, uid=uid, body=b.body, image=photo(b.image))
    if staff:
        await notify(d, t.uid, f"reply:{mid}", f"Ответ поддержки №{i}: " + b.body)
    return i


@app.post("/api/tickets")
async def send(b: Message, d=D, u=U):
    return await message(d, u.id, b)


@app.post("/api/admin/reply")
async def reply(b: Message, d=D, u=A):
    return await message(d, u.id, b, True)


@app.post("/api/tickets/{i}/close")
async def close(i: int, d=D, u=U):
    require(await one(d, tickets, tickets.c.id == i, tickets.c.uid == u.id))
    require(
        not await one(d, payouts, payouts.c.ticket == i, payouts.c.status == "pending"),
        "Дождитесь решения по заявке на вывод",
        409,
    )
    await edit(d, tickets, i, closed=True)


async def thread(d, i):
    data = await rows(
        d,
        select(messages)
        .where(messages.c.ticket == i)
        .order_by(messages.c.id.desc())
        .limit(30),
    )
    for x in data:
        x["image"] = base64.b64encode(x["image"]).decode() if x["image"] else ""
    return data[::-1]


@app.get("/api/admin/messages/{i}")
async def admin_messages(i: int, d=D, u=A):
    return await thread(d, i)


@app.get("/api/tickets/{i}")
async def history(i: int, d=D, u=U):
    require(await one(d, tickets, tickets.c.id == i, tickets.c.uid == u.id))
    return await thread(d, i)
