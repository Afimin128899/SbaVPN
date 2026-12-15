"""Activate RUB wallet prices and configured external payment providers on the site."""

import argparse
import asyncio
import json
from decimal import ROUND_CEILING, Decimal

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert

from backend.core import add, cache, db, edit, env, now, one
from backend.funding import coefficient
from backend.integrations.payments import configured, units
from backend.schema import audit, providers, settings, tariffs, users
from backend.site_pricing import missing_keys
from backend.wallet import refresh_rate
from scripts.tariffs import stars_price


async def publish(d, uid, rate, *, bot=None):
    ready = ["wallet"]
    factors = {}
    if bot and configured("stars"):
        ready.append("stars")
    for m in ("xrocket", "usdt", "lave", "ton"):
        missing = (
            missing_keys(m)
            if m != "ton"
            else ([] if configured(m) else ["CRYPTO_TOKEN"])
        )
        factors[m] = await coefficient(m)
        if not factors[m]:
            missing.append("TOPUP_TON_PER_USD" if m == "ton" else "TOPUP_USDT_PER_USD")
        if missing:
            print(m, "· нужны", ", ".join(missing))
        else:
            ready.append(m)
    updated = 0
    plans = (
        (
            await d.execute(
                select(tariffs)
                .where(tariffs.c.enabled, ~tariffs.c.trial)
                .with_for_update()
            )
        )
        .mappings()
        .all()
    )
    for t in plans:
        prices = dict(t.prices)
        if not prices.get("wallet") and t.cost > 0:
            prices["wallet"] = int(
                (Decimal(t.cost) * Decimal("1.30") * rate).to_integral_value(
                    rounding=ROUND_CEILING
                )
            )
        if not prices.get("wallet"):
            print("Нет себестоимости для тарифа", t.id)
            continue
        if "stars" in ready and not prices.get("stars") and 0 < t.cost <= 10000:
            prices["stars"] = stars_price(t.cost, 30)
        for m in ready:
            if m in ("wallet", "stars") or prices.get(m):
                continue
            cur = {"lave": "USD", "ton": "TON"}.get(m, "USDT")
            n = int(
                (
                    Decimal(prices["wallet"]) * factors[m] * units[cur] / 100 / rate
                ).to_integral_value(rounding=ROUND_CEILING)
            )
            if n > 0 and (m != "lave" or 10 <= n <= 1000000):
                prices[m] = n
        if prices != t.prices:
            await edit(d, tariffs, t.id, prices=prices)
            await add(d, audit, uid=uid, action="rub_prices", target=str(t.id))
            updated += 1
    await activate(d, uid, ready, bot)
    print("Тарифов обновлено", updated, "· включены", ", ".join(ready))
    print("Ссылки на оплату СБП выдаёт владелец панели")


async def activate(d, uid, ready, bot):
    current = await one(d, settings, settings.c.key == "rub_catalog", lock=True)
    config = {
        **(current.value if current else {}),
        "enabled": True,
        "bot": current.value.get("bot", False)
        if current and bot is None
        else bool(bot),
    }
    if bot is not None:
        await add(d, audit, uid=uid, action="rub_bot", target=str(bot))
    print("Рублёвые операции в боте", "включены" if config["bot"] else "отключены")
    await d.execute(
        insert(settings)
        .values(key="rub_catalog", value=config, created=now())
        .on_conflict_do_update(index_elements=[settings.c.key], set_={"value": config})
    )
    for m in ready:
        await d.execute(
            insert(providers)
            .values(name=m, enabled=True, created=now())
            .on_conflict_do_update(
                index_elements=[providers.c.name], set_={"enabled": True}
            )
        )
        await add(d, audit, uid=uid, action="enable_payment", target=m)


async def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--bot", action=argparse.BooleanOptionalAction, default=None)
    parser.add_argument("--price-list", action="store_true")
    args = parser.parse_args()
    if args.price_list:
        from scripts.prices import main as apply_prices

        await apply_prices()
    owner = env("ADMIN_IDS", "").split(",")[0].strip()
    if not owner.isdigit():
        raise SystemExit("Проверьте ADMIN_IDS")
    raw = await cache.get("usd:rub")
    if not raw or now() - json.loads(raw)["updated"] > 86400:
        await refresh_rate()
        raw = await cache.get("usd:rub")
    rate = Decimal(json.loads(raw)["rate"])
    if not rate.is_finite() or not 0 < rate <= 10000:
        raise SystemExit("Проверьте курс ЦБ")
    async with db.begin() as d:
        u = await one(d, users, users.c.tg == int(owner), ~users.c.blocked)
        if not u:
            raise SystemExit("Откройте /start с аккаунта владельца")
        await publish(d, u.id, rate, bot=args.bot)


if __name__ == "__main__":
    asyncio.run(main())
