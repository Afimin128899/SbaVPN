"""Telegram campaign first-touch attribution and date-scoped cohort economics."""

import re
import secrets
from datetime import UTC, date, datetime
from decimal import ROUND_HALF_UP, Decimal

from sqlalchemy import select, text
from sqlalchemy.dialects.postgresql import insert

from .analytics import DAY, ORDER_FACTS, bounds, fx_quote, sales_metrics
from .core import add, count, edit, env, now, one, require, rows
from .schema import audit, campaign_spend, campaign_starts, campaigns

PAYLOAD = r"ad_([A-Za-z0-9_-]{16})"


async def record_start(d, uid, payload, new_user):
    match = re.fullmatch(PAYLOAD, payload)
    if not match:
        return
    cid = await d.scalar(
        select(campaigns.c.id).where(campaigns.c.code == match[1], campaigns.c.enabled)
    )
    if cid is not None:
        await d.execute(
            insert(campaign_starts)
            .values(cid=cid, uid=uid, created=now(), attributed=new_user)
            .on_conflict_do_nothing()
        )


def present(c):
    result = dict(c)
    bot = (env("BOT_USERNAME", "") or "").lstrip("@")
    result["link"] = (
        f"https://t.me/{bot}?start=ad_{c['code']}"
        if re.fullmatch(r"[A-Za-z0-9_]{3,32}", bot)
        else None
    )
    return result


async def create(d, uid, name, source, budget):
    name, source = name.strip(), source.strip()
    require(name and source, "Укажите название и источник кампании")
    await d.execute(text("SELECT pg_advisory_xact_lock(783128727165318871)"))
    require(await count(d, campaigns) < 500, "Достигнут лимит в 500 кампаний", 409)
    cid = await add(
        d,
        campaigns,
        name=name,
        source=source,
        code=secrets.token_urlsafe(12),
        budget_kopecks=budget,
    )
    await add(d, audit, uid=uid, action="campaign_create", target=str(cid))
    return present(await one(d, campaigns, campaigns.c.id == cid))


async def set_status(d, uid, cid, enabled):
    require(
        await one(d, campaigns, campaigns.c.id == cid, lock=True),
        "Кампания не найдена",
        404,
    )
    await edit(d, campaigns, cid, enabled=enabled)
    await add(
        d,
        audit,
        uid=uid,
        action="campaign_enable" if enabled else "campaign_disable",
        target=str(cid),
    )
    return {"id": cid, "enabled": enabled}


async def set_spend(d, uid, cid, day: date, kopecks: int):
    campaign = await one(d, campaigns, campaigns.c.id == cid)
    require(campaign, "Кампания не найдена", 404)
    first = datetime.fromtimestamp(campaign.created, UTC).date()
    require(
        first <= day <= datetime.fromtimestamp(now(), UTC).date(),
        "Дата расхода вне срока кампании",
    )
    stmt = insert(campaign_spend).values(
        created=now(),
        cid=cid,
        day=(day - date(1970, 1, 1)).days,
        kopecks=kopecks,
    )
    await d.execute(
        stmt.on_conflict_do_update(
            index_elements=[campaign_spend.c.cid, campaign_spend.c.day],
            set_={"kopecks": stmt.excluded.kopecks},
        )
    )
    await add(
        d, audit, uid=uid, action="campaign_spend", target=f"{cid}:{day}:{kopecks}"
    )
    return {"id": cid, "day": day, "kopecks": kopecks}


COHORT = (
    """
WITH """
    + ORDER_FACTS
    + """,
starts AS (
 SELECT cid,uid,created,attributed FROM ad_campaign_starts
 WHERE created>=:since AND created<:until
),
attributed AS (
 SELECT cid,uid,created FROM starts WHERE attributed
),
first_trials AS (
 SELECT a.cid,a.uid,min(o.ts) AS ts FROM attributed a JOIN issued_orders o
   ON o.uid=a.uid AND o.ts>=a.created AND o.trial
 GROUP BY a.cid,a.uid
),
first_paid AS (
 SELECT a.cid,a.uid,min(o.ts) AS ts FROM attributed a JOIN paid_orders o
   ON o.uid=a.uid AND o.ts>=a.created
 GROUP BY a.cid,a.uid
),
results AS (
 SELECT cid,'starts' AS kind,count(*) AS n FROM starts GROUP BY cid
 UNION ALL SELECT cid,'registrations',count(*) FROM attributed GROUP BY cid
 UNION ALL SELECT cid,'trials',count(*) FROM first_trials GROUP BY cid
 UNION ALL SELECT cid,'buyers',count(*) FROM first_paid GROUP BY cid
 UNION ALL
 SELECT t.cid,'trial_buyers',count(*) FROM first_trials t JOIN first_paid p
   ON t.cid=p.cid AND t.uid=p.uid AND p.ts>=t.ts GROUP BY t.cid
 UNION ALL
 SELECT cid,'spend',sum(kopecks) FROM ad_campaign_spend
   WHERE day>=:first_day AND day<:last_day GROUP BY cid
),
entries(cid, currency, amount, fee, cost) AS (
 SELECT a.cid, o.currency, o.paid, o.fee, CASE WHEN o.cost_verified THEN o.cost END
 FROM attributed a JOIN paid_orders o ON o.uid=a.uid AND o.ts>=a.created
 UNION ALL
 SELECT a.cid,'RUB',s.amount,0,s.cost
 FROM attributed a JOIN traffic_sales s ON s.uid=a.uid AND s.settled>=a.created
 WHERE s.settled<:until AND s.status='issued' AND NOT s.sandbox
)
SELECT cid,kind,'' AS dim,n,NULL AS amount,NULL AS fees,NULL AS fees_known,
 NULL AS costs,NULL AS costs_known FROM results
UNION ALL
SELECT cid,'revenue',currency,count(*),sum(amount),sum(fee),count(fee),sum(cost),count(cost)
FROM entries GROUP BY cid,currency
"""
)


def rounded(value):
    return int(Decimal(value).quantize(Decimal("1"), rounding=ROUND_HALF_UP))


async def report(d, days, start, end):
    ts = now()
    since, until = bounds(days, start, end, ts)
    fx = await fx_quote(ts)
    by_id = {}
    for c in await rows(d, select(campaigns).order_by(campaigns.c.id.desc())):
        by_id[c["id"]] = dict(
            **present(c),
            starts=0,
            registrations=0,
            trials=0,
            buyers=0,
            trial_buyers=0,
            spend=None,
            cac_kopecks=None,
            roi_bp=None,
            revenue={},
        )
    args = dict(
        since=since,
        until=until,
        first_day=since // DAY,
        last_day=(until - 1) // DAY + 1,
    )
    for row in await d.execute(text(COHORT), args):
        result = by_id.get(row.cid)
        if result is None:
            continue
        if row.kind == "revenue":
            result["revenue"][row.dim] = sales_metrics(row, fx)
        else:
            result[row.kind] = int(row.n)
    for result in by_id.values():
        spend, buyers = result["spend"], result["buyers"]
        if spend is not None and buyers:
            result["cac_kopecks"] = rounded(Decimal(spend) / buyers)
        # Compare actual RUB ad spend with estimated RUB sales margin only.
        # Do not silently drop non-RUB orders or invent missing fees/FX/cost.
        revenue = result["revenue"]
        if spend and set(revenue) <= {"RUB"}:
            margin = revenue["RUB"]["margin_estimate_minor"] if revenue else 0
            if margin is not None:
                result["roi_bp"] = rounded(Decimal((margin - spend) * 10000) / spend)
    return dict(
        from_date=datetime.fromtimestamp(since, UTC).date(),
        to_date=datetime.fromtimestamp(until - 1, UTC).date(),
        campaigns=list(by_id.values()),
    )
