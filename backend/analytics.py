"""Owner analytics based on committed PostgreSQL business events (UTC)."""

import json
from datetime import UTC, date, datetime, time
from decimal import ROUND_CEILING, ROUND_HALF_UP, Decimal, InvalidOperation

from redis.exceptions import RedisError
from sqlalchemy import func, select, text

from .core import cache, now, require
from .integrations.hexpartners import sandbox
from .schema import users

DAY = 86400
TODAY = "UTC"

# Fulfillment, not invoice creation or wallet debit, recognizes a sale. The
# event table can contain retries; reduce it to one fact per order first.
ORDER_FACTS = """
issued_orders AS (
 SELECT o.id, o.uid, o.renew, o.amount, o.cost, o.currency,
        o.snapshot->>'trial' = 'true' AS trial,
        i.ts, i.cost_verified, p.amount AS paid, p.fee
 FROM orders o
 JOIN LATERAL (
   SELECT min(e.created) FILTER (WHERE e.event='issued') AS ts,
          bool_or(e.event='vpn_charge') AS cost_verified
   FROM payment_events e WHERE e.oid=o.id AND e.event IN ('issued','vpn_charge')
 ) i ON i.ts < :until
 LEFT JOIN payments p ON p.oid=o.id
 WHERE o.tid IS NOT NULL AND o.status='issued'
   AND o.snapshot #>> '{vpn_request,sandbox}' IS DISTINCT FROM 'true'
),
paid_orders AS (
 SELECT * FROM issued_orders WHERE NOT coalesce(trial, false) AND paid > 0
)
"""

ANALYTICS = (
    """
WITH """
    + ORDER_FACTS
    + """,
first_trials AS (
 SELECT uid, min(ts) AS ts FROM issued_orders WHERE trial GROUP BY uid
),
first_sales AS (
 SELECT uid, min(ts) AS ts FROM paid_orders GROUP BY uid
),
external_deposits AS (
 SELECT w.created AS ts,w.amount,
   CASE WHEN left(w.ref,5)='fund:' THEN coalesce(o.method,'unknown')
        WHEN left(w.ref,4)='sbp:' THEN 'sbp' ELSE 'crypto' END AS method
 FROM wallet_entries w LEFT JOIN orders o
   ON o.ref=substr(w.ref,6) AND left(w.ref,5)='fund:' AND o.tid IS NULL
 WHERE w.amount>0 AND split_part(w.ref,':',1) IN ('fund','crypto','sbp')
   AND w.created>=:since AND w.created<:until
),
packs AS (
 SELECT * FROM traffic_sales
 WHERE status='issued' AND NOT sandbox AND settled>=:since AND settled<:until
),
facts(ts, metric, dim, uid, amount, fee, cost) AS (
 SELECT created,'registrations','',id,0,NULL::bigint,NULL::bigint FROM users
   WHERE created>=:since AND created<:until
 UNION ALL
 SELECT created,'visitors','',uid,0,NULL,NULL FROM visits
   WHERE created>=:since AND created<:until
 UNION ALL
 SELECT t.ts,'trials','',t.uid,0,NULL,NULL FROM first_trials t
   WHERE t.ts>=:since
 UNION ALL
 SELECT t.ts,'converted','',t.uid,0,NULL,NULL FROM first_trials t
   JOIN first_sales p ON p.uid=t.uid AND p.ts>=t.ts WHERE t.ts>=:since
 UNION ALL
 SELECT ts, CASE WHEN renew IS NULL THEN 'purchases' ELSE 'renewals' END,
   '',uid,0,NULL,NULL FROM paid_orders WHERE ts>=:since
 UNION ALL
 SELECT ts,'revenue',currency,uid,paid,fee,CASE WHEN cost_verified THEN cost END
   FROM paid_orders WHERE ts>=:since
 UNION ALL
 SELECT settled,CASE WHEN upgrade_tid IS NULL THEN 'traffic' ELSE 'upgrades' END,
   '',uid,0,NULL,NULL FROM packs
 UNION ALL
 SELECT settled,'revenue','RUB',uid,amount,0,cost FROM packs
 UNION ALL
 SELECT ts,'topups',method,NULL,amount,NULL,NULL FROM external_deposits
 UNION ALL
 SELECT r.created,'referrals','',r.uid,0,NULL,NULL FROM referrals r
   WHERE r.created>=:since AND r.created<:until
 UNION ALL
 SELECT r.created,'referral_commission','RUB',r.uid,r.rub_kopecks,NULL,NULL
   FROM referral_rewards r JOIN issued_orders o ON o.id=r.oid
   WHERE r.created>=:since AND r.created<:until AND r.rub_kopecks>0
 UNION ALL
 SELECT r.created,'referral_commission','RUB',r.uid,r.commission,NULL,NULL
   FROM fund_rewards r WHERE r.created>=:since AND r.created<:until AND r.commission>0
 UNION ALL
 SELECT r.created,'referral_bonus','RUB',r.uid,r.first_bonus,NULL,NULL
   FROM fund_rewards r WHERE r.created>=:since AND r.created<:until AND r.first_bonus>0
 UNION ALL
 SELECT r.reviewed,'referral_payout','RUB',r.uid,r.amount,NULL,NULL FROM referral_payouts r
   WHERE r.status='paid' AND r.reviewed>=:since AND r.reviewed<:until
), grouped AS (
 SELECT ts/86400 AS day, metric, dim,
   CASE WHEN metric='visitors' THEN count(DISTINCT uid) ELSE count(*) END AS n,
   sum(amount) AS amount, sum(fee) AS fees, count(fee) AS fees_known,
   sum(cost) AS costs, count(cost) AS costs_known
 FROM facts GROUP BY GROUPING SETS ((ts/86400,metric,dim),(metric,dim))
)
SELECT * FROM grouped ORDER BY day NULLS FIRST, metric, dim
"""
)

SPEND = """
WITH verified(ts,cost) AS (
 SELECT i.ts, o.cost
 FROM orders o JOIN LATERAL (
  SELECT min(created) AS ts FROM payment_events
  WHERE oid=o.id AND event='vpn_charge'
 ) i ON i.ts < :until
 WHERE o.status='issued' AND o.snapshot #>> '{vpn_request,sandbox}' = 'false'
 UNION ALL
 SELECT settled,cost FROM traffic_sales
 WHERE status='issued' AND NOT sandbox AND settled>0 AND settled<:until
)
SELECT min(ts) AS first, coalesce(sum(cost) FILTER(WHERE ts>=:since),0) AS spend
FROM verified
"""


def bounds(days: int, start: date | None, end: date | None, ts: int):
    today = ts // DAY * DAY
    if start is None and end is None:
        require(days in (1, 7, 30, 90, 365), "Выберите период от 1 до 365 дней")
        return today - (days - 1) * DAY, ts + 1
    require(
        start is not None
        and end is not None
        and date(2000, 1, 1) <= start <= end <= datetime.fromtimestamp(ts, UTC).date()
        and (end - start).days < 366,
        "Укажите две даты не более чем на 366 дней, без будущих дат",
    )
    lo = int(datetime.combine(start, time.min, UTC).timestamp())
    hi = int(datetime.combine(end, time.min, UTC).timestamp()) + DAY
    return lo, min(hi, ts + 1)


def decimal_amount(raw):
    try:
        n = Decimal(raw)
        return n if n.is_finite() and 0 <= n < 10**12 else None
    except (InvalidOperation, ValueError, TypeError):
        return None


async def fx_quote(ts):
    try:
        stored = json.loads(await cache.get("usd:rub") or "null")
        if not isinstance(stored, dict):
            return None
        rate = decimal_amount(stored.get("rate"))
        updated = stored.get("updated")
        if not rate or type(updated) is not int or not 0 <= ts - updated < DAY:
            return None
        return dict(rate=str(rate), date=str(stored.get("date", "")))
    except (ValueError, RedisError):
        return None


def sales_metrics(row, fx):
    fees, costs = row.fees_known == row.n, row.costs_known == row.n
    rate = (
        Decimal(1)
        if row.dim == "USD"
        else (Decimal(fx["rate"]) if row.dim == "RUB" and fx else None)
    )
    margin = None
    if fees and costs and rate is not None:
        margin = int(
            (Decimal(row.amount - row.fees) - row.costs * rate).quantize(
                Decimal("1"), rounding=ROUND_HALF_UP
            )
        )
    return dict(
        sales=int(row.n),
        gross_minor=int(row.amount),
        fee_minor=int(row.fees) if fees else None,
        fees_unknown=int(row.n) - row.fees_known,
        cogs_usd_cent=int(row.costs) if costs else None,
        cogs_known_usd_cent=int(row.costs or 0),
        costs_unknown=int(row.n) - row.costs_known,
        margin_estimate_minor=margin,
    )


def blank():
    return dict(
        registrations=0,
        visitors=0,
        purchases=0,
        renewals=0,
        trials=0,
        converted=0,
        referrals=0,
        traffic=0,
        upgrades=0,
        referral_commission=0,
        referral_bonus=0,
        referral_payout=0,
        topups={},
        revenue={},
    )


async def provider_forecast(d, ts):
    cutoff = ts // DAY * DAY
    row = (
        await d.execute(text(SPEND), dict(since=cutoff - 30 * DAY, until=cutoff))
    ).one()
    # Include the first recorded day, not fictitious zero-spend days before it.
    days = 0 if row.first is None else min(30, cutoff // DAY - row.first // DAY)
    available = None
    if not sandbox():
        try:
            available = decimal_amount(await cache.get("balance"))
        except RedisError:
            pass
    balance = int(available * 100) if available is not None else None
    spend = Decimal(row.spend)
    output = dict(
        balance_usd_cent=balance,
        observed_days=days,
        observed_spend_usd_cent=int(spend),
        estimated_days_left=None,
        additional_7d_usd_cent=None,
        additional_30d_usd_cent=None,
    )
    if days >= 7 and spend > 0 and balance is not None:
        daily = spend / days
        output["estimated_days_left"] = int(Decimal(balance) / daily)
        for period in (7, 30):
            output[f"additional_{period}d_usd_cent"] = max(
                0,
                int((daily * period).to_integral_value(rounding=ROUND_CEILING))
                - balance,
            )
    return output


def apply_row(out, row, fx):
    if row.metric == "revenue":
        out["revenue"][row.dim] = sales_metrics(row, fx)
    elif row.metric == "topups":
        out["topups"][row.dim] = dict(count=row.n, amount_kopecks=int(row.amount))
    else:
        out[row.metric] = int(row.amount) if row.dim == "RUB" else row.n


def csv_export(data):
    import csv
    from io import StringIO

    out = StringIO()
    out.write("\ufeff")
    writer = csv.writer(out, delimiter=";")
    writer.writerow(
        [
            "Дата (UTC)",
            "Новые аккаунты",
            "Уникальные со входом",
            "Пробники",
            "Купили после пробника",
            "Покупки",
            "Продления",
            "Выручка RUB, ₽",
            "Продаж RUB",
            "Пополнений, шт",
            "Пополнено, ₽",
        ]
    )
    for day in data.get("series", []):
        revenue = (day.get("revenue") or {}).get("RUB") or {}
        topups = day.get("topups") or {}
        writer.writerow(
            [
                day["date"],
                day.get("registrations", 0),
                day.get("visitors", 0),
                day.get("trials", 0),
                day.get("converted", 0),
                day.get("purchases", 0),
                day.get("renewals", 0),
                f"{int(revenue.get('gross_minor') or 0) / 100:.2f}",
                int(revenue.get("sales") or 0),
                sum(int(item.get("count") or 0) for item in topups.values()),
                f"{sum(int(item.get('amount_kopecks') or 0) for item in topups.values()) / 100:.2f}",
            ]
        )
    return out.getvalue()


async def report(d, days=30, start=None, end=None):
    ts = now()
    since, until = bounds(days, start, end, ts)
    fx = await fx_quote(ts)
    by_day = {day: blank() for day in range(since // DAY, (until - 1) // DAY + 1)}
    total = blank()
    for row in await d.execute(text(ANALYTICS), dict(since=since, until=until)):
        out = total if row.day is None else by_day[row.day]
        apply_row(out, row, fx)
    previous = blank()
    span = until - since
    for row in await d.execute(text(ANALYTICS), dict(since=since - span, until=since)):
        if row.day is None:
            apply_row(previous, row, fx)
    return dict(
        registered_users=await d.scalar(select(func.count()).select_from(users)),
        from_date=datetime.fromtimestamp(since, UTC).date(),
        to_date=datetime.fromtimestamp(until - 1, UTC).date(),
        timezone=TODAY,
        fx=fx,
        total=total,
        previous_total=previous,
        series=[
            dict(date=datetime.fromtimestamp(day * DAY, UTC).date(), **value)
            for day, value in by_day.items()
        ],
        forecast=await provider_forecast(d, ts),
    )
