"""Access decisions for an already issued subscription. Times are Unix seconds."""

import asyncio
import logging
from datetime import datetime, timedelta, timezone

from redis.exceptions import RedisError
from sqlalchemy.exc import SQLAlchemyError

from backend.core import cache, db, enqueue, notify, now

MSK = timezone(timedelta(hours=3))


def deadline(end, *, short=False):
    return datetime.fromtimestamp(end, MSK).strftime(
        "%d.%m.%Y" if short else "%d.%m.%Y %H:%M МСК"
    )


def subscription_state(status, end, days, stamp):
    # A recorded deadline can expire an active term before the webhook arrives.
    # An inconsistent lifetime date or missing term is not proof of expiry.
    if status == "active" and days > 0 and 0 < end <= stamp:
        return "expired"
    return status


def access_open(status, end, stamp):
    # The provider sends lifetime subscriptions with a future compatibility date.
    # Fail closed for invalid dates, even if the status still says active.
    return status == "active" and end > stamp


def renewable(status, end, term, transition):
    return (
        status in ("active", "expired")
        and end > 0
        and term.enabled
        and term.days > 0
        and not term.trial
        and not transition
    )


# Only a short-lived, non-identifying indication of the last failed import.
# Never persist the request, the provider body, a subscription URL, HWID or IP.
RECENT = 300
REASONS = {
    "limit": "Достигнут лимит устройств. Чтобы подключить новое устройство, отключите старое.",
    "full": "Все места заняты. Для нового устройства нужно освободить место. Если это устройство уже в списке, откройте диагностику.",
    "hwid": "Для подключения нужен идентификатор устройства. Проверьте отправку HWID в VPN-приложении.",
    "refused": "Не удалось обновить профиль. В разделе «Диагностика» проверьте срок подписки и свободные места.",
    "frozen": "Подписка приостановлена. Для восстановления доступа обратитесь в поддержку.",
    "unavailable": "Подписка неактивна. Проверьте её статус в SbaVPN.",
}


def notice_key(sid, end):
    return f"connect-denied:{sid}:{end}"


def slots_key(sid, end):
    return f"connect-full:{sid}:{end}"


async def recent_notices(items, *, include_slots=False):
    if not items:
        return {}
    try:
        async with asyncio.timeout(0.5):
            keys = [notice_key(s["id"], s["end"]) for s in items]
            if include_slots:
                keys.extend(slots_key(s["id"], s["end"]) for s in items)
            values = await cache.mget(keys)
            if include_slots:
                for i, item in enumerate(items):
                    if (
                        not values[i]
                        and item["devices"] > 0
                        and values[i + len(items)] == str(item["devices"])
                    ):
                        values[i] = "full"
    except (TimeoutError, RedisError):
        return {}
    return {
        item["id"]: REASONS[reason]
        for item, reason in zip(items, values)
        if reason in REASONS
    }


async def remember_slots(sub, count):
    if sub.transition or not sub.devices:
        return
    if count < sub.devices:
        await clear_notice(sub.id, sub.end, capacity_only=True)
        return
    try:
        async with asyncio.timeout(0.5):
            if count == sub.devices:
                # Evidence for browser visitors. Existing clients must still reach HexPartners.
                await cache.set(slots_key(sub.id, sub.end), str(count), ex=RECENT)
            else:
                await cache.delete(slots_key(sub.id, sub.end))
    except (TimeoutError, RedisError):
        pass


async def clear_notice(sid, end, *, capacity_only=False):
    try:
        async with asyncio.timeout(0.5):
            key = notice_key(sid, end)
            if capacity_only:
                # A fresh empty slot invalidates occupancy, but never a simultaneous HWID error.
                await cache.eval(
                    """redis.call('del',KEYS[2])
                       local v=redis.call('get',KEYS[1])
                       if v=='limit' or v=='full' then return redis.call('del',KEYS[1]) end
                       return 0""",
                    2,
                    key,
                    slots_key(sid, end),
                )
            else:
                await cache.delete(key, slots_key(sid, end))
    except (TimeoutError, RedisError):
        pass  # The hint is short-lived. A successful removal must stay successful.


async def queue_notice(d, item, reason, stamp):
    if reason == "expired" and 0 < item.end <= stamp and item.days:
        if item.alerts:
            # One idempotency key for scheduler, client access and webhook.
            await notify(
                d, item.uid, f"expire:{item.id}:{item.end}:0", "Срок подписки истёк."
            )
        return
    if not item.access_alerts:
        return
    if reason == "expired":
        reason = "unavailable"
    key = f"access:{item.id}:{item.end}:{reason}:{stamp // 21600}"
    await notify(d, item.uid, key, REASONS[reason])


async def report_denial(item, reason):
    """Only for a signed URL fetched by a VPN client. No reseller credentials on this host."""
    stamp = now()
    try:
        async with asyncio.timeout(1.5):
            if reason in ("limit", "refused", "hwid"):
                # An unclassified subsequent denial should not erase a clear signal.
                stored = await cache.set(
                    notice_key(item.id, item.end),
                    reason,
                    ex=RECENT,
                    nx=reason == "refused",
                )
                if reason == "refused" and not stored:
                    return
            # One check per affected subscription. Ordinary refreshes do not touch the reseller API.
            if reason == "refused":
                async with db.begin() as d:
                    key = f"check-access:{item.id}:{item.end}:{stamp // RECENT}"
                    await enqueue(d, "check_access", item.id, key)
                return
            if not (item.alerts if reason == "expired" else item.access_alerts):
                return
            throttle = f"throttle:access:{item.id}:{item.end}:{reason}"
            # A failed DB transaction must not suppress all retries for six hours.
            if not await cache.set(throttle, "1", nx=True, ex=30):
                return
            async with db.begin() as d:
                await queue_notice(d, item, reason, stamp)
            await cache.expire(throttle, 21600)
    except (TimeoutError, RedisError, SQLAlchemyError):
        # Notification failure must not change the provider's HTTP outcome.
        logging.getLogger("uvicorn.error").warning("Subscription notice unavailable")
