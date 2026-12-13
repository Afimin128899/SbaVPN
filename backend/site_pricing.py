"""Publish missing site prices for selected providers. Never touches Stars."""

import json
from decimal import ROUND_CEILING, Decimal
from typing import Literal

from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert

from backend.core import add, digest, edit, env, now, require, rows
from backend.integrations.payments import configured, units
from backend.schema import audit, providers, tariffs

credentials = {
    "wallet": ("SBP_INSTRUCTIONS",),
    "xrocket": ("XROCKET_TOKEN", "XROCKET_WEBHOOK_SECRET"),
    "usdt": ("CRYPTO_TOKEN",),
    "lave": ("LAVE_API_KEY", "LAVE_WEBHOOK_SECRET"),
}


class SitePricing(BaseModel):
    methods: list[Literal["wallet", "xrocket", "usdt", "lave"]] = Field(
        min_length=1, max_length=4
    )
    markup: int = Field(ge=0, le=1000, strict=True)
    usdt_per_usd: Decimal | None = Field(default=None, gt=0, le=100, decimal_places=6)
    rub_per_usd: Decimal | None = Field(default=None, gt=0, le=10000, decimal_places=4)
    quote: str = Field("", max_length=64)
    model_config = {"extra": "forbid"}


def missing_keys(method):
    missing = [k for k in credentials[method] if not env(k)]
    if not missing and not configured(method):
        missing.append("XROCKET_TESTNET несовместим с текущим режимом VPN")
    if method == "lave" and (env("LAVE_HOST") or "laveshka.io") not in (
        "laveshka.io",
        "laveshka.org",
    ):
        missing.append("LAVE_HOST")
    return missing


async def payment_status(d):
    enabled = set(await d.scalars(select(providers.c.name).where(providers.c.enabled)))
    prices = list(
        await d.scalars(
            select(tariffs.c.prices).where(tariffs.c.enabled, ~tariffs.c.trial)
        )
    )
    return [
        dict(
            method=m,
            missing=missing_keys(m),
            enabled=m in enabled,
            plans=sum(bool(p.get(m)) for p in prices),
        )
        for m in credentials
    ]


def sale_prices(cost, policy):
    require(cost > 0, "Не задана себестоимость")
    usd = Decimal(cost) * (100 + policy.markup) / 10000
    result = {}
    for method in set(policy.methods):
        if method == "wallet":
            require(policy.rub_per_usd, "Укажите расчётный курс ₽ за 1 USD")
            result[method] = int(
                (usd * policy.rub_per_usd * units["RUB"]).to_integral_value(
                    rounding=ROUND_CEILING
                )
            )
        elif method == "lave":
            cents = int((usd * 100).to_integral_value(rounding=ROUND_CEILING))
            if 10 <= cents <= 1000000:
                result[method] = cents
        else:
            require(policy.usdt_per_usd, "Укажите расчётное количество USDT за 1 USD")
            cents = int(
                (usd * policy.usdt_per_usd * 100).to_integral_value(
                    rounding=ROUND_CEILING
                )
            )
            result[method] = cents * (units["USDT"] // 100)
    require(
        all(0 < n <= 10**15 for n in result.values()), "Цена вне допустимого диапазона"
    )
    return result


async def publish_prices(d, uid, policy: SitePricing, *, preview: bool):
    methods = sorted(set(policy.methods))
    for method in methods:
        missing = missing_keys(method)
        require(not missing, "Проверьте параметры " + ", ".join(missing))
    query = (
        select(tariffs)
        .where(tariffs.c.enabled, ~tariffs.c.trial)
        .order_by(tariffs.c.id)
    )
    plans = await rows(d, query if preview else query.with_for_update())
    summary = []
    changes = {}
    for t in plans:
        prices = t["prices"]
        updates = {}
        if not t["discount"] and t["cost"] > 0:
            updates = {
                m: n
                for m, n in sale_prices(t["cost"], policy).items()
                if m not in prices
            }
        changes[t["id"]] = updates
        summary.append(
            dict(
                id=t["id"],
                name=t["name"],
                days=t["days"],
                devices=t["devices"],
                cost=t["cost"],
                discount=t["discount"],
                prices={m: prices[m] for m in methods if m in prices},
                new=updates,
            )
        )
    require(summary, "Сначала опубликуйте платные тарифы")
    for method in methods:
        require(
            any(method in p["prices"] or method in p["new"] for p in summary),
            f"Нет подходящих цен для {method}. Проверьте стоимость и скидки.",
        )
    quote = digest(json.dumps([uid, methods, summary], sort_keys=True))
    if not preview:
        require(
            quote == policy.quote, "Данные изменились. Сначала пересчитайте цены.", 409
        )
        for t in plans:
            updates = changes[t["id"]]
            if updates:
                await edit(d, tariffs, t["id"], prices=t["prices"] | updates)
                await add(d, audit, uid=uid, action="site_prices", target=str(t["id"]))
        for method in methods:
            await d.execute(
                insert(providers)
                .values(name=method, enabled=True, created=now())
                .on_conflict_do_update(
                    index_elements=[providers.c.name], set_={"enabled": True}
                )
            )
            await add(d, audit, uid=uid, action="enable_payment", target=method)
    return dict(
        quote=quote,
        plans=summary,
        methods=methods,
        updated=sum(bool(p) for p in changes.values()),
    )
