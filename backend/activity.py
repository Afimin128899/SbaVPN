"""Daily logins and confirmed business events. Never expose invoice or profile URLs."""

from sqlalchemy import text
from sqlalchemy.dialects.postgresql import insert

from .core import now, require
from .schema import visits


async def visit(d, uid, channel):
    ts = now()
    stmt = insert(visits).values(
        uid=uid, channel=channel, created=ts, day=ts // 86400, hits=1
    )
    await d.execute(
        stmt.on_conflict_do_update(
            index_elements=["uid", "channel", "day"],
            set_={"created": stmt.excluded.created, "hits": visits.c.hits + 1},
        )
    )


# Payments are counted at confirmation, trials only after successful provisioning.
# Top-ups use actual wallet credits, excluding referrals, grants and debits.
FEED = """
WITH activity(uid,ts,kind,detail,amount,currency,hits,seq) AS (
 SELECT id,created,'registration','',0,'',1,id FROM users WHERE created>=:since
 UNION ALL
 SELECT uid,created,'visit',channel,0,'',hits,id FROM visits WHERE created>=:since
 UNION ALL
 SELECT o.uid,p.created,CASE WHEN o.renew IS NULL THEN 'purchase' ELSE 'renew' END,
   o.snapshot->>'name',p.amount,p.currency,1,p.id
 FROM payments p JOIN orders o ON o.id=p.oid
 WHERE o.tid IS NOT NULL AND o.status!='refunded' AND p.created>=:since AND p.amount>0
 UNION ALL
 SELECT o.uid,e.created,'trial',o.snapshot->>'name',0,'',1,e.id
 FROM payment_events e JOIN orders o ON o.id=e.oid
 WHERE e.event='issued' AND e.created>=:since AND o.snapshot->>'trial'='true'
 UNION ALL
 SELECT uid,settled,'traffic',CASE WHEN upgrade_tid IS NULL THEN CAST(gb AS text)||' ГБ' ELSE 'Смена тарифа' END,amount,'RUB',1,id FROM traffic_sales WHERE status='issued' AND settled>=:since
 UNION ALL
 SELECT w.uid,w.created,'deposit',coalesce(o.method,split_part(w.ref,':',1)),w.amount,'RUB',1,w.id
 FROM wallet_entries w LEFT JOIN orders o ON w.ref='fund:' || o.ref
 WHERE w.created>=:since AND w.amount>0 AND split_part(w.ref,':',1) IN ('fund','crypto','sbp')
), matched AS (
 SELECT a.*,u.name,u.username,u.tg FROM activity a JOIN users u ON a.uid=u.id
 WHERE (:q='' OR CAST(u.tg AS text)=:q OR strpos(lower(u.username),lower(:q))>0 OR strpos(lower(u.name),lower(:q))>0)
)
"""


async def report(d, days, kind, q, page):
    require(
        days in (1, 7, 30, 90)
        and 0 <= page <= 100000
        and len(q) <= 80
        and kind
        in (
            "",
            "visit",
            "registration",
            "trial",
            "purchase",
            "renew",
            "deposit",
            "traffic",
        )
    )
    args = dict(
        since=(now() // 86400 - days + 1) * 86400,
        q=q.strip().lstrip("@"),
        kind=kind,
        offset=page * 25,
    )
    summary = (
        (
            await d.execute(
                text(
                    FEED
                    + """
    SELECT count(distinct uid) FILTER(WHERE kind='visit') AS visitors,
      count(*) FILTER(WHERE kind='registration') AS registrations,
      count(*) FILTER(WHERE kind='trial') AS trials,
      count(*) FILTER(WHERE kind='purchase') AS purchases,
      count(*) FILTER(WHERE kind='renew') AS renewals,
      count(*) FILTER(WHERE kind='deposit') AS deposits,
      coalesce(sum(amount) FILTER(WHERE kind='deposit'),0) AS kopecks
    FROM matched"""
                ),
                args,
            )
        )
        .mappings()
        .one()
    )
    conversion = (
        (
            await d.execute(
                text(
                    FEED
                    + """
    SELECT count(*) AS started, count(*) FILTER(WHERE EXISTS(
    SELECT 1 FROM payments p JOIN orders o ON p.oid=o.id
    WHERE o.uid=t.uid AND o.tid IS NOT NULL AND p.amount>0 AND o.status!='refunded' AND p.created>=t.ts
    )) AS converted FROM (SELECT uid,min(ts) ts FROM matched WHERE kind='trial' GROUP BY uid) t"""
                ),
                args,
            )
        )
        .mappings()
        .one()
    )
    items = (
        (
            await d.execute(
                text(
                    FEED
                    + """
    SELECT * FROM matched WHERE (:kind='' OR kind=:kind)
    ORDER BY ts DESC,kind,seq DESC LIMIT 26 OFFSET :offset"""
                ),
                args,
            )
        )
        .mappings()
        .all()
    )
    return dict(
        conversion=dict(conversion),
        summary=dict(summary),
        items=[dict(x) for x in items[:25]],
        more=len(items) > 25,
    )
