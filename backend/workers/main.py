import asyncio
import json
import sys

from aiogram import Bot
from aiogram.exceptions import (
    TelegramBadRequest,
    TelegramForbiddenError,
    TelegramRetryAfter,
)
from aiogram.types import FSInputFile, InlineKeyboardButton, InlineKeyboardMarkup
from fastapi import HTTPException
from sqlalchemy import delete, func, select

from backend.assets import root
from backend.backup import KIND, export_loop
from backend.core import (
    add,
    cache,
    db,
    edit,
    enqueue,
    env,
    notify,
    now,
    one,
    require,
    reveal,
)
from backend.integrations.hexpartners import ProviderError, hexapi
from backend.integrations.payments import adapters
from backend.sales import (
    cancel,
    credit,
    fulfill,
    owned,
    reconcile,
    reward,
    stars,
    subvalues,
)
from backend.schema import (
    casts,
    deliveries,
    events,
    jobs,
    logs,
    notes,
    orders,
    rewards,
    sessions,
    subs,
    users,
)
from backend.wallet import refresh_rate
from bot import icons


async def deliver(d, bot, j):
    ads = j.kind == "ad"
    obj = await one(
        d, deliveries if ads else notes, (deliveries if ads else notes).c.id == j.target
    )
    u = await one(d, users, users.c.id == obj.uid)
    if ads:
        b = await one(d, casts, casts.c.id == obj.bid)
        if b.cancelled or not u.marketing or u.blocked:
            await edit(d, deliveries, obj.id, status="skipped")
            return
        kb = (
            InlineKeyboardMarkup(
                inline_keyboard=[[InlineKeyboardButton(text=b.button, url=b.url)]]
            )
            if b.button
            else None
        )
    else:
        if u.blocked or (obj.key.startswith("expire:") and not u.alerts):
            return
        kb = None
        if obj.key.startswith("issue:"):
            o = await one(d, orders, orders.c.ref == obj.key[6:])
            s = await owned(d, u.id, o.issued)
            if s.link and s.status == "active":
                kb = InlineKeyboardMarkup(
                    inline_keyboard=[
                        [InlineKeyboardButton(text="Подключиться", url=reveal(s.link))],
                        [InlineKeyboardButton(text="Инструкция", callback_data="help")],
                    ]
                )
    await asyncio.sleep(0.065)
    if not await cache.set(f"send:{u.id}", 1, nx=True, ex=1):
        raise ProviderError("telegram_limit", 2)
    state = "sent"

    async def send(rows, custom):
        markup = InlineKeyboardMarkup(inline_keyboard=rows) if rows else None
        if ads and b.image:
            await bot.send_photo(
                u.tg, FSInputFile(root / b.image), caption=b.body, reply_markup=markup
            )
        else:
            await bot.send_message(
                u.tg, b.body if ads else obj.body, reply_markup=markup
            )

    try:
        if kb:
            icons.ids = json.loads(await cache.get(f"icons:{bot.id}") or "{}")
            await icons.with_icons(kb.inline_keyboard, send)
        else:
            await send([], False)
    except TelegramRetryAfter as e:
        raise ProviderError("telegram_limit", e.retry_after + 1)
    except (TelegramForbiddenError, TelegramBadRequest):
        state = "failed"
        await add(d, logs, action="delivery", error="telegram_rejected")
    if ads:
        await edit(d, deliveries, obj.id, status=state)
    else:
        await edit(d, notes, obj.id, sent=state == "sent")


async def work(d, j, bot):
    k, i = j.kind, j.target
    if k in ("notify", "ad"):
        return await deliver(d, bot, j)
    if k == "release":
        r = await one(d, rewards, rewards.c.id == i, lock=True)
        if not r.paid and r.release <= now():
            await credit(d, r.uid, r.amount, "referral")
            await edit(d, rewards, i, paid=True)
        return
    if k == "star_sync":
        # Recover an update lost after Telegram acknowledged it, without trusting the client.
        transactions = (await bot.get_star_transactions(limit=100)).transactions
        for tx in transactions:
            src = tx.source
            if (
                getattr(src, "transaction_type", None) != "invoice_payment"
                or not src.invoice_payload
            ):
                continue
            if await one(
                d,
                orders,
                orders.c.ref == src.invoice_payload,
                orders.c.status.in_(["pending", "expired"]),
                orders.c.method == "stars",
            ):
                try:
                    await stars(
                        d, src.user.id, src.invoice_payload, tx.amount, "XTR", tx.id
                    )
                except HTTPException:
                    await add(d, logs, action=k, error="star_mismatch")
        return
    if k == "balance":
        v = await hexapi.balance()
        await cache.set("balance", v["spendable_usd"], ex=600)
        return
    if k == "sync":
        s = await one(d, subs, subs.c.id == i, lock=True)
        v = await hexapi.info(s.remote)
        await edit(d, subs, i, **subvalues(v))
        return
    o = await one(d, orders, orders.c.id == i, lock=True)
    if k == "invoice":
        if o.status != "pending" or o.url:
            return
        if o.expires < now():
            return await cancel(d, o, "expired")
        pid, url = await adapters[o.method].create(o)
        require(url.startswith("https://"))
        await edit(d, orders, i, provider_id=pid, url=url)
        if o.method == "stars":
            await notify(
                d,
                o.uid,
                "invoice:" + o.ref,
                "Счёт готов. Нажмите «Обновить статус» в заказе или откройте историю платежей в Mini App.",
            )
    elif k == "check":
        if o.status != "pending":
            return
        await reconcile(d, o)
        if (
            o.expires < now()
            and (await one(d, orders, orders.c.id == i)).status == "pending"
        ):
            if o.method == "stars" or not o.provider_id:
                await cancel(d, o, "expired")
            elif o.url:
                # Provider may still settle a pending redirect. Keep the reservation until terminal state.
                await edit(d, orders, i, url="")
    elif k == "issue":
        await fulfill(d, o)
    elif k == "extra":
        s = await owned(d, o.uid, o.issued, True)
        days = o.snapshot["extra"]
        if "extra_cap" not in o.snapshot:
            cap = await hexapi.quote(s.remote, days)
            await edit(d, orders, i, snapshot={**o.snapshot, "extra_cap": cap})
            await enqueue(d, "extra", i, "extra-quoted:" + o.ref)
            return
        cap = o.snapshot["extra_cap"]
        v = await hexapi.extra(s.remote, o.ref + "-extra", days, cap)
        await edit(d, subs, s.id, **subvalues(v))
        await edit(d, orders, i, cost=o.cost + cap)
        await add(d, events, oid=i, event="extra", detail=str(cap))
    elif k == "reward":
        await reward(d, o)
    else:
        raise ValueError()


async def tick(bot):
    async with db.begin() as d:
        q = (
            select(jobs)
            .where(~jobs.c.done, jobs.c.due <= now(), jobs.c.kind != KIND)
            .order_by(jobs.c.due, jobs.c.id)
            .limit(1)
            .with_for_update(skip_locked=True)
        )
        j = (await d.execute(q)).mappings().first()
        if not j:
            return False
        try:
            async with d.begin_nested():
                await work(d, j, bot)
            await edit(d, jobs, j.id, done=True, error="")
        except Exception as e:
            code = e.code if isinstance(e, ProviderError) else type(e).__name__
            delay = max(getattr(e, "delay", 1), min(3600, 2 ** min(12, j.attempts + 1)))
            await edit(
                d, jobs, j.id, attempts=j.attempts + 1, error=code, due=now() + delay
            )
            await add(d, logs, action=j.kind, error=code)
        return True


async def schedule():
    async with db.begin() as d:
        from sqlalchemy import text

        if not await d.scalar(text("select pg_try_advisory_xact_lock(182902)")):
            return
        n = now()
        await d.execute(delete(sessions).where(sessions.c.expires <= n))
        await d.execute(
            delete(jobs).where(
                jobs.c.done,
                jobs.c.created < n - 86400 * 3,
                jobs.c.kind.in_(["check", "balance", "sync", "star_sync"]),
            )
        )
        if await one(
            d, orders, orders.c.method == "stars", orders.c.status == "pending"
        ):
            await enqueue(d, "star_sync", 0, f"stars:{n // 120}")
        if env("HEXPARTNERS_API_KEY"):
            await enqueue(d, "balance", 0, f"balance:{n // 300}")
        for t, k, conds in [
            (
                orders,
                "check",
                [
                    orders.c.status == "pending",
                    (orders.c.method != "stars") | (orders.c.expires <= n),
                ],
            ),
            (subs, "sync", [subs.c.synced < n - 3600, subs.c.status != "expired"]),
        ]:
            busy = select(jobs.c.target).where(~jobs.c.done, jobs.c.kind == k)
            # Process the least recently checked records first, even with >300 pending orders.
            last_check = (
                select(func.max(jobs.c.created))
                .where(jobs.c.kind == k, jobs.c.target == t.c.id)
                .correlate(t)
                .scalar_subquery()
            )
            for i in await d.scalars(
                select(t.c.id)
                .where(*conds, ~t.c.id.in_(busy))
                .order_by(last_check.asc().nulls_first(), t.c.id)
                .limit(300)
            ):
                await enqueue(d, k, i, f"{k}:{i}:{n // 60}")
        for s in (
            await d.execute(
                select(subs).where(
                    subs.c.status != "frozen",
                    subs.c.end <= n + 604800,
                    subs.c.end > n - 86400,
                )
            )
        ).mappings():
            days = (s.end - n + 86399) // 86400
            if days in (0, 1, 3, 7) and (not days or s.end - s.created > days * 86400):
                await notify(
                    d,
                    s.uid,
                    f"expire:{s.id}:{s.end}:{days}",
                    (
                        f"До окончания подписки №{s.id} осталось {days} дн."
                        if days
                        else f"Срок подписки №{s.id} истёк."
                    )
                    + " /subscriptions",
                )
        for b in (
            await d.execute(
                select(casts).where(
                    ~casts.c.queued, ~casts.c.cancelled, casts.c.send_at <= n
                )
            )
        ).mappings():
            active = select(subs.c.uid).where(subs.c.status == "active", subs.c.end > n)
            q = select(users.c.id).where(users.c.marketing, ~users.c.blocked)
            if b.segment == "active":
                q = q.where(users.c.id.in_(active))
            elif b.segment == "inactive":
                q = q.where(~users.c.id.in_(active))
            elif b.segment.startswith("ids:"):
                q = q.where(
                    users.c.id.in_([int(x) for x in b.segment[4:].split(",") if x])
                )
            q = q.where(
                ~users.c.id.in_(
                    select(deliveries.c.uid).where(deliveries.c.bid == b.id)
                )
            ).limit(500)
            ids = list(await d.scalars(q))
            for uid in ids:
                await enqueue(
                    d,
                    "ad",
                    await add(d, deliveries, bid=b.id, uid=uid, status="queued"),
                )
            if len(ids) < 500:
                await edit(d, casts, b.id, queued=True)


async def main():
    mode = sys.argv[1]
    async with Bot(env("BOT_TOKEN")) as bot:
        if mode == "worker":
            await asyncio.gather(process(mode, bot), export_loop(bot))
        else:
            await process(mode, bot)


async def process(mode, bot):
    while True:
        await cache.set(mode, str(now()), ex=180)
        if mode == "scheduler":
            await schedule()
            if await cache.set("cbr:poll", "1", ex=3600, nx=True):
                try:
                    await refresh_rate()
                except Exception:
                    await cache.expire("cbr:poll", 300)
                    async with db.begin() as d:
                        await add(d, logs, action="usd_rub", error="rate_unavailable")
            await asyncio.sleep(30)
        elif not await tick(bot):
            await asyncio.sleep(1)


if __name__ == "__main__":
    asyncio.run(main())
