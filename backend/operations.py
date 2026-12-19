"""Owner reporting and durable settlement of failed purchases."""

from datetime import datetime, timedelta, timezone
from decimal import Decimal

from sqlalchemy import select, text

from .core import add, edit, env, notify, now, one, require, rows
from .integrations.hexpartners import ProviderError, hexapi
from .integrations.payments import units
from .schema import (
    admins,
    events,
    jobs,
    orders,
    refund_receipts,
    roles,
    traffic_sales,
    users,
    wallet_entries,
)
from .wallet import display


def money(n, cur):
    return f"{Decimal(n) / units[cur]:f} {cur}"


async def owners(d, key, body):
    for uid in await d.scalars(
        select(admins.c.uid)
        .join(roles)
        .join(users, users.c.id == admins.c.uid)
        .where(roles.c.role == "owner", admins.c.enabled, ~users.c.blocked)
    ):
        await notify(d, uid, f"ops:{uid}:{key}", body)


async def emit(d, uid, key, body):
    user = await one(d, users, users.c.id == uid)
    await owners(d, key, f"{body}\n{user.name[:50]} · ID {user.tg}")


async def low_balance(d, n):
    limit = int(env("LOW_DEPOSIT_CENTS", "500") or 500)
    if n < limit:
        await owners(
            d,
            f"low:{now() // 21600}",
            f"Депозит HexPartners · {money(n, 'USD')}\nОсталось меньше {money(limit, 'USD')}. Пополните депозит для выдачи подписок.",
        )


async def daily(d, ts):
    msk = timezone(timedelta(hours=3))
    date = datetime.fromtimestamp(ts, msk)
    end = int(date.replace(hour=0, minute=0, second=0, microsecond=0).timestamp())
    from .schema import notes

    if not await d.scalar(
        select(admins.c.id)
        .join(roles)
        .where(admins.c.enabled, roles.c.role == "owner")
        .limit(1)
    ):
        return
    if not await d.scalar(
        select(notes.c.id).where(notes.c.key.like(f"ops:%:daily:{end}")).limit(1)
    ):
        await send_report(d, end)


async def send_report(d, end):
    params = dict(since=end - 86400, until=end)
    data = (
        (
            await d.execute(
                text("""
    SELECT p.currency,count(*) AS n,sum(p.amount) AS gross,sum(o.cost) FILTER(WHERE o.status='issued') AS cost
    FROM payments p JOIN orders o ON p.oid=o.id
    WHERE p.created>=:since AND p.created<:until AND o.tid IS NOT NULL AND o.status!='refunded'
    GROUP BY p.currency"""),
                params,
            )
        )
        .mappings()
        .all()
    )
    pack = (
        (
            await d.execute(
                text(
                    "SELECT count(*) AS n, sum(amount) AS gross,sum(cost) AS cost FROM traffic_sales WHERE settled>=:since AND settled<:until AND status='issued'"
                ),
                params,
            )
        )
        .mappings()
        .one()
    )
    w = (
        (
            await d.execute(
                text("""SELECT coalesce(sum(amount) FILTER(WHERE split_part(ref,':',1) IN ('sbp','fund','crypto')),0) AS deposits,
    coalesce(sum(amount) FILTER(WHERE ref like 'pack-refund:%' OR ref like 'refund:%'),0) AS returns
    FROM wallet_entries WHERE created>=:since AND created<:until"""),
                params,
            )
        )
        .mappings()
        .one()
    )
    day = datetime.fromtimestamp(end - 1, timezone(timedelta(hours=3))).strftime(
        "%d.%m.%Y"
    )
    lines = [
        f"Отчёт за {day} · МСК",
        f"Пополнения · {display(w.deposits, None)}",
        f"Возвраты на баланс · {display(w.returns, None)}",
        f"Покупки и продления · {sum(x.n for x in data)}",
    ]
    lines.extend(money(x.gross, x.currency) for x in data)
    lines += [
        f"Пакеты и смена тарифа · {pack.n} · {display(pack.gross or 0, None)}",
        "Себестоимость исполненных продаж · "
        + money((pack.cost or 0) + sum(x.cost or 0 for x in data), "USD"),
    ]
    await owners(d, f"daily:{end}", "\n".join(lines))


def quota_warning(s):
    if not s or not s.traffic_cap or s.status != "active" or s.end <= now():
        return None
    cap = s.traffic_cap
    left = max(0, cap - s.used)
    for pct in (0, 10, 20):
        if left * 100 <= pct * cap:
            return (
                f"quota:{s.id}:{s.end}:{cap}:{pct}",
                f"Белые списки · осталось {left / 2**30:.2f} ГБ из {cap / 2**30:g} ГБ.\n"
                + (
                    "Пакет закончился."
                    if not left
                    else "Проверьте остаток перед подключением."
                ),
            )
    return None


async def quota(d, s):
    if warning := quota_warning(s):
        await notify(d, s.uid, *warning)


async def problems(d):
    return await rows(
        d,
        text("""
    SELECT 'order' AS kind,o.id,o.uid,o.created,o.amount,o.currency,o.method,o.status,j.error,j.attempts
    FROM orders o LEFT JOIN background_jobs j ON j.target=o.id AND j.kind='issue' AND NOT j.done
    WHERE o.status='paid' AND (o.created<extract(epoch from now())-300 OR j.attempts>0)
    UNION ALL SELECT 'traffic',t.id,t.uid,t.created,t.amount,'RUB',CASE WHEN t.upgrade_tid IS NULL THEN 'traffic' ELSE 'upgrade' END,t.status,j.error,j.attempts FROM traffic_sales t
    LEFT JOIN background_jobs j ON j.target=t.id AND j.kind='traffic' AND NOT j.done
    WHERE t.status='pending' AND (t.created<extract(epoch from now())-300 OR j.attempts>0)
    ORDER BY created LIMIT 100"""),
    )


async def resolve(d, kind, i, action, reference=""):
    require(
        kind in ("traffic", "order") and action in ("retry", "refund", "check", "hold")
    )
    pack = kind == "traffic"
    job = await one(
        d,
        jobs,
        jobs.c.kind == ("traffic" if pack else "issue"),
        jobs.c.target == i,
        ~jobs.c.done,
        lock=True,
    )
    t = traffic_sales if pack else orders
    o = await one(d, t, t.c.id == i, lock=True)
    require(
        job and o and o.status == ("pending" if pack else "paid"),
        "Заказ уже обработан",
        409,
    )
    from .integrations.hexpartners import sandbox

    require(
        (o.sandbox if pack else o.snapshot["vpn_request"]["sandbox"]) == sandbox(),
        "Сначала восстановите исходный режим API",
    )
    try:
        op = (await hexapi.operation(o.ref))["operation"]
        require(op["custom_id"] == o.ref)
        state = op["status"]
    except ProviderError as e:
        if e.code != "operation_not_found":
            raise
        state = "not_found"
    if action == "check":
        return dict(status=state, ref=o.ref)
    if action == "retry":
        require(job.error != "refund_hold", "Выдача остановлена для возврата", 409)
        require(
            state in ("done", "failed", "not_found") and now() - o.created < 604800,
            "Требуется ручная сверка у поставщика",
        )
        await edit(d, jobs, job.id, due=now(), error="")
        return {"status": "queued"}
    require(
        state == "failed" and o.amount > 0,
        "Возврат разрешён только после подтверждения отказа поставщиком",
        409,
    )
    require(action != "hold" or (not pack and o.method != "wallet"))
    if not pack and o.method == "wallet":
        from .sales import refund_wallet_order

        await refund_wallet_order(d, o)
        await edit(d, jobs, job.id, done=True)
        return {"status": "refunded"}
    if pack:
        await add(
            d,
            wallet_entries,
            uid=o.uid,
            amount=o.amount,
            ref="pack-refund:" + o.ref,
        )
        msg = f"Возвращено на баланс · {display(o.amount, None)}"
    elif o.method == "prepaid":
        require(action == "refund")
        msg = f"Возвращено единиц SbaVPN · {o.amount}"
    else:
        if action == "hold":
            await edit(d, jobs, job.id, due=253402300799, error="refund_hold")
            return dict(status="hold")
        require(job.error == "refund_hold", "Сначала остановите выдачу")
        reference = reference.strip()
        require(
            5 <= len(reference) <= 128,
            "Сначала верните платёж через кассу и укажите номер возврата",
        )
        require(
            not await one(d, refund_receipts, refund_receipts.c.reference == reference),
            "Возврат с таким номером уже зарегистрирован",
            409,
        )
        await add(d, refund_receipts, oid=i, reference=reference)
        msg = "Возврат зарегистрирован · " + money(o.amount, o.currency)
    await edit(d, jobs, job.id, done=True)
    if pack:
        await edit(d, t, i, status="refunded", settled=now())
    else:
        await edit(d, t, i, status="refunded")
        await add(d, events, oid=i, event="refund")
    await notify(d, o.uid, f"refund:{kind}:{i}", msg)
    return {"status": "refunded"}
