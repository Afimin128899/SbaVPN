"""A failed profile refresh can have several causes. Read-only provider checks belong
on the private worker, never on the public subscription gateway.
"""

from types import SimpleNamespace

from fastapi import HTTPException

from .access import RECENT, access_open, notice_key, queue_notice, subscription_state
from .core import cache, edit, now, one
from .devices import list_devices
from .integrations.hexpartners import ProviderError, hexapi
from .sales import subvalues
from .schema import subs, tariffs, users


async def refresh_status(d, user, sub, plan):
    """Caller holds the subscription lock. Reject a mismatched account before any write."""
    info = await hexapi.info(sub.remote)
    values = subvalues(info, remote=sub.remote)
    if (
        info.get("telegram_id") not in (None, user.tg)
        or info.get("external_user_id") not in (None, "", f"sba-{user.id}")
        or info.get("plan_uuid") not in (None, plan.plan)
    ):
        raise ProviderError("invalid_response")
    await edit(d, subs, sub.id, **values)
    return info, await one(d, subs, subs.c.id == sub.id)


async def check_access(d, job):
    stamp = now()
    if stamp - job.created >= RECENT:
        return
    sub = await one(d, subs, subs.c.id == job.target, lock=True)
    if not sub or not job.key.startswith(f"check-access:{sub.id}:{sub.end}:"):
        return
    user = await one(d, users, users.c.id == sub.uid)
    key = notice_key(sub.id, sub.end)
    if user.blocked or await cache.get(key) != "refused":
        return
    plan = await one(d, tariffs, tariffs.c.id == sub.tid)
    reason = "refused"
    # Bound background usage separately so a flurry of denials cannot consume
    # the whole reseller allowance. The shared HexPartnersClient still limits all calls.
    allowance = f"access-checks:{stamp // 60}"
    async with cache.pipeline(transaction=True) as pipe:
        hits, _ = await pipe.incr(allowance).expire(allowance, 120, nx=True).execute()
    if hits <= 5:
        try:
            _, current = await refresh_status(d, user, sub, plan)
            state = subscription_state(current.status, current.end, plan.days, stamp)
            if not access_open(current.status, current.end, stamp):
                reason = state if state in ("expired", "frozen") else "unavailable"
            elif current.end != sub.end or current.transition:
                return
            elif current.devices:
                listed = await list_devices(d, current)
                if len(listed) == current.devices:
                    # No HWID stored. This proves occupancy, not why a particular
                    # existing device was denied.
                    reason = "full"
            sub = current
        except (HTTPException, ProviderError):
            # Unknown or unverified response: keep the generic explanation.
            pass
    if reason == "full":
        changed = await cache.eval(
            """if redis.call('get',KEYS[1]) ~= 'refused' then return 0 end
               redis.call('set',KEYS[1],'full','EX',ARGV[1]); return 1""",
            1,
            key,
            RECENT,
        )
        if not changed:
            return
    await queue_notice(
        d,
        SimpleNamespace(
            id=sub.id,
            end=sub.end,
            uid=user.id,
            days=plan.days,
            alerts=user.alerts,
            access_alerts=user.access_alerts,
        ),
        reason,
        stamp,
    )
