"""Server-side step-up authentication for privileged changes."""

import hmac
import re
from uuid import uuid4

import pyotp
from cryptography.fernet import InvalidToken
from fastapi import HTTPException
from sqlalchemy import select

from .core import add, cache, db, edit, now, one, require, reveal
from .schema import admins, audit, roles, users

SENSITIVE_OPERATIONS = {
    "personal_offer",
    "offer_settings",
    "approve_sbp",
    "reject_sbp",
    "issue_crypto",
    "issue_invoice",
    "payout_paid",
    "payout_reject",
    "grant",
    "credit",
    "rub_price",
    "telegram_rub",
    "tariffs",
    "promo_codes",
    "import",
    "provider",
    "rates",
    "funding",
    "referral",
    "traffic_prices",
    "admin",
    "retry",
}


def support_scope(method, path):
    return (
        method == "POST"
        and path == "/api/admin/reply"
        or method == "GET"
        and (
            path == "/api/admin/support_tickets"
            or re.fullmatch(r"/api/admin/messages/[1-9][0-9]*", path) is not None
        )
    )


def sensitive_action(op, data):
    return op in SENSITIVE_OPERATIONS or (
        op == "resolve" and data.get("action") != "check"
    )


async def rate_hits(key, ttl):
    async with cache.pipeline(transaction=True) as pipe:
        hits, _ = await pipe.incr(key).expire(key, ttl, nx=True).execute()
    return hits


def totp_step(a, otp, ts):
    """Match and consume the same clock step, including at a 30s boundary."""
    if not re.fullmatch(r"[0-9]{6}", otp):
        return None
    step = ts // 30
    if step <= a.last_step:
        return None
    try:
        expected = pyotp.TOTP(reveal(a.otp)).at(ts)
    except (InvalidToken, ValueError, TypeError):
        return None
    return step if hmac.compare_digest(expected, otp) else None


async def admin_step_up(uid, otp, purpose):
    """Commit valid TOTP consumption even if the later business operation fails."""
    if not otp:
        raise HTTPException(
            403,
            "Введите новый код из приложения 2FA",
            headers={"X-Sba-Step-Up": "required"},
        )
    bucket = now() // 300
    key = f"admin-otp:{uid}:{bucket}"
    from .operations import owners

    async with db.begin() as d:
        a = await one(d, admins, admins.c.uid == uid, admins.c.enabled, lock=True)
        role = await d.scalar(
            select(roles.c.role)
            .select_from(admins)
            .join(roles, roles.c.id == admins.c.role_id)
            .join(users, users.c.id == admins.c.uid)
            .where(admins.c.uid == uid, admins.c.enabled, ~users.c.blocked)
        )
        require(a and role == "owner", "Отказано", 403)
        require(
            int(await cache.get(key) or 0) < 5,
            "Слишком много попыток. Повторите через 5 минут.",
            429,
        )
        stamp = now()
        step = totp_step(a, otp, stamp)
        if step is not None:
            await edit(d, admins, a.id, last_step=step)
        await add(
            d,
            audit,
            uid=uid,
            action="2fa_passed" if step else "2fa_denied",
            target=purpose,
        )
        if step is None and await rate_hits(key, 310) >= 3:
            await owners(
                d,
                f"security-2fa:{uid}:{bucket}",
                f"Безопасность: несколько неудачных подтверждений 2FA · администратор №{uid}.",
            )
    require(
        step is not None,
        "Дождитесь следующего кода 2FA"
        if stamp // 30 <= a.last_step
        else "Неверный код 2FA",
        409 if stamp // 30 <= a.last_step else 403,
    )


async def security_notice(d, uid, action, target=""):
    """Audit and queue owner-only alert atomically with the privileged change."""
    from .operations import owners

    await add(d, audit, uid=uid, action=action, target=target)
    await owners(
        d,
        f"security:{uuid4().hex}",
        f"Безопасность: {action} · администратор №{uid}"
        + (f" · {target}" if target else ""),
    )
