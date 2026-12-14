"""Referral earnings in kopecks, separate from legacy bonus points.

Only pending and completed payout rows debit released RUB earnings. A rejected
request is never debited. This service records decisions; it cannot send money.
"""

from sqlalchemy import func, select

from .core import add, edit, notify, now, one, require, setting
from .schema import (
    admins,
    fund_rewards,
    messages,
    payouts,
    refs,
    rewards,
    roles,
    subs,
    tickets,
    users,
    wallet_entries,
)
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
    stamp = now()
    value = fund_rewards.c.commission + fund_rewards.c.first_bonus
    released, held = (
        await d.execute(
            select(
                func.sum(value).filter(fund_rewards.c.release <= stamp),
                func.sum(value).filter(fund_rewards.c.release > stamp),
            ).where(fund_rewards.c.uid == uid)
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
        minimum=100 * cfg.get("payout_rub", 500),
        on_deposit=cfg.get("on_deposit", False),
        threshold=cfg.get("threshold_rub", 120),
        welcome=cfg.get("welcome_rub", 5),
        inviter=cfg.get("inviter_rub", 10),
        deposit_percent=cfg.get("deposit_percent", 20),
        available=int(released or 0)
        + int(earned or 0)
        - int(paid or 0)
        - int(reserved or 0),
        pending=int(held or 0) + int(pending or 0),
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
        amount >= info["minimum"],
        f"Для заявки нужно не менее {info['minimum'] // 100} ₽ доступных начислений",
        409,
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


def audience(uid):
    paid = (
        select(wallet_entries.c.id)
        .where(
            wallet_entries.c.uid == refs.c.uid,
            wallet_entries.c.ref.like("crypto:%")
            | wallet_entries.c.ref.like("sbp:%")
            | wallet_entries.c.ref.like("fund:%"),
        )
        .exists()
    )
    active = (
        select(subs.c.id)
        .where(subs.c.uid == refs.c.uid, subs.c.status == "active", subs.c.end > now())
        .exists()
    )
    return select(
        refs.c.id, refs.c.created, paid.label("funded"), active.label("active")
    ).where(refs.c.parent == uid)


async def statistics(d, uid):
    group = audience(uid).subquery()
    total, funded, active = (
        await d.execute(
            select(
                func.count(group.c.id),
                func.count().filter(group.c.funded),
                func.count().filter(group.c.active),
            )
        )
    ).one()
    since = now() - 30 * 86400
    purchase, month = (
        await d.execute(
            select(
                func.sum(rewards.c.rub_kopecks),
                func.sum(rewards.c.rub_kopecks).filter(rewards.c.created >= since),
            ).where(rewards.c.uid == uid)
        )
    ).one()
    commissions, bonuses, recent = (
        await d.execute(
            select(
                func.sum(fund_rewards.c.commission),
                func.sum(fund_rewards.c.first_bonus),
                func.sum(fund_rewards.c.commission + fund_rewards.c.first_bonus).filter(
                    fund_rewards.c.created >= since
                ),
            ).where(fund_rewards.c.uid == uid)
        )
    ).one()
    purchase, commissions, bonuses = [
        int(x or 0) for x in (purchase, commissions, bonuses)
    ]
    return dict(
        invited=total,
        funded=funded,
        active=active,
        conversion=round(100 * funded / total, 1) if total else 0,
        total=purchase + commissions + bonuses,
        month=int(month or 0) + int(recent or 0),
        commissions=commissions,
        bonuses=bonuses,
        purchases=purchase,
    )
