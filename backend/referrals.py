"""Referral earnings in kopecks, separate from legacy bonus points.

Only pending and completed payout rows debit released RUB earnings. A rejected
request is never debited. This service records decisions; it cannot send money.
"""

from sqlalchemy import func, select

from .core import add, edit, notify, now, one, require, setting
from .schema import admins, messages, payouts, rewards, roles, tickets, users
from .wallet import display

MINIMUM = 50_000
METHODS = {"sbp": "СБП", "crypto": "Криптовалюта"}


def percent(cfg):
    value = cfg.get("percent")
    return value if type(value) is int and 0 <= value <= 100 else 0


async def referral_info(d, uid):
    cfg = await setting(d, "referral")
    earned, pending = (
        await d.execute(
            select(
                func.sum(rewards.c.rub_kopecks).filter(rewards.c.paid),
                func.sum(rewards.c.rub_kopecks).filter(~rewards.c.paid),
            ).where(rewards.c.uid == uid)
        )
    ).one()
    paid, reserved, ticket, method = (
        await d.execute(
            select(
                func.sum(payouts.c.amount).filter(payouts.c.status == "paid"),
                func.sum(payouts.c.amount).filter(payouts.c.status == "pending"),
                func.max(payouts.c.ticket).filter(payouts.c.status == "pending"),
                func.max(payouts.c.method).filter(payouts.c.status == "pending"),
            ).where(payouts.c.uid == uid)
        )
    ).one()
    return dict(
        percent=percent(cfg),
        currency=cfg.get("currency", ""),
        hold=cfg.get("hold", 0),
        limit=cfg.get("limit", 0),
        fixed=cfg.get("fixed", 0),
        first=cfg.get("first", 0),
        renew=cfg.get("renew", 0),
        minimum=MINIMUM,
        available=int(earned or 0) - int(paid or 0) - int(reserved or 0),
        pending=int(pending or 0),
        reserved=int(reserved or 0),
        ticket=ticket,
        method=method,
    )


async def request_payout(d, uid, method, expected=None):
    """Make one support ticket and reserve the released RUB balance atomically."""
    require(method in METHODS, "Выберите СБП или криптовалюту")
    user = await one(d, users, users.c.id == uid, lock=True)
    require(user and not user.blocked, "Доступ ограничен", 403)
    info = await referral_info(d, uid)
    if info["ticket"]:
        require(info["method"] == method, "У вас уже есть заявка на рассмотрении", 409)
        return info["ticket"]
    amount = info["available"]
    require(
        amount >= MINIMUM, "Для заявки нужно не менее 500 ₽ доступных начислений", 409
    )
    require(
        expected is None or amount == expected,
        "Сумма изменилась. Подтвердите её заново.",
        409,
    )
    owners = list(
        await d.scalars(
            select(admins.c.uid)
            .join(roles)
            .join(users, users.c.id == admins.c.uid)
            .where(
                admins.c.enabled,
                ~users.c.blocked,
                roles.c.role == "owner",
                admins.c.uid != uid,
            )
        )
    )
    require(owners, "Нет доступного оператора для выплаты. Напишите в поддержку.", 503)
    label = METHODS[method]
    ticket = await add(d, tickets, uid=uid, category=f"Вывод · {label}")
    await add(
        d,
        payouts,
        uid=uid,
        ticket=ticket,
        method=method,
        amount=amount,
        status="pending",
    )
    await add(
        d,
        messages,
        uid=uid,
        ticket=ticket,
        body=(
            f"Вывод реферального дохода: {display(amount, None)} · {label}. "
            "Сумма зарезервирована. Поддержка уточнит реквизиты в этом обращении. "
            "Не отправляйте пароли, коды подтверждения или секретные ключи."
        ),
    )
    for owner in owners:
        await notify(
            d,
            owner,
            f"payout:{ticket}:{owner}",
            f"Заявка на вывод №{ticket}. Проверьте раздел выплат и обращение в админке.",
        )
    return ticket


async def review_payout(d, reviewer, ticket, paid):
    """Owner records a manual transfer already made, or releases a reservation."""
    payout = await one(d, payouts, payouts.c.ticket == ticket, lock=True)
    require(
        payout and payout.status == "pending",
        "Заявка уже обработана или отсутствует",
        409,
    )
    require(payout.uid != reviewer, "Свои заявки обрабатывать нельзя", 403)
    status = "paid" if paid else "rejected"
    await edit(d, payouts, payout.id, status=status, reviewer=reviewer, reviewed=now())
    body = (
        "Оператор отметил выплату как выполненную."
        if paid
        else "Заявка отклонена. Резерв снят, сумма снова доступна."
    )
    await add(d, messages, ticket=ticket, uid=reviewer, body=body)
    await edit(d, tickets, ticket, closed=True)
    await notify(
        d, payout.uid, f"payout-result:{ticket}", f"Заявка на вывод №{ticket}. {body}"
    )
    return {"status": status}
