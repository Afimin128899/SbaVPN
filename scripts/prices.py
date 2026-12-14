"""One-time owner price import, with no external requests."""

import argparse
import asyncio
import csv
from collections import defaultdict
from hashlib import sha256
from pathlib import Path

from sqlalchemy import select

from backend.core import add, db, edit, env, one, rows
from backend.sales import catalog, lifetime_id
from backend.schema import audit, providers, settings, tariffs, users

SOURCE = Path(__file__).with_name("prices.csv")


def prices():
    with SOURCE.open(encoding="utf-8-sig", newline="") as file:
        data = {}
        for item in csv.DictReader(file):
            key = int(item["days"]), int(item["devices"])
            rub = int(item["rub"])
            if key in data or not 1 <= rub <= 1000000 or key[0] < 0 or key[1] < 1:
                raise ValueError(f"Проверьте строку {key} в prices.csv")
            data[key] = rub * 100
        return data


def money(n):
    return "нет" if n is None else f"{n // 100},{n % 100:02d} ₽"


async def apply_prices(d, uid, *, force=False):
    if force:
        return await restore_list(d, uid)
    plans = defaultdict(list)
    for t in await rows(
        d,
        select(tariffs)
        .where(tariffs.c.enabled, ~tariffs.c.trial)
        .order_by(tariffs.c.id)
        .with_for_update(),
    ):
        plans[t["days"], t["devices"]].append(t)
    action = "rub_list_" + sha256(SOURCE.read_bytes()).hexdigest()[:16]
    done = set(await d.scalars(select(audit.c.target).where(audit.c.action == action)))
    changed = 0
    for (days, devices), price in prices().items():
        label = f"{str(days) + ' дн.' if days else 'Навсегда'} · {devices} устр."
        candidates = plans[days, devices]
        if len(candidates) != 1:
            print(
                label,
                "· пропуск ·",
                "нет активного тарифа"
                if not candidates
                else "несколько совпадений, выберите в админке",
            )
            continue
        t = candidates[0]
        if str(t["id"]) in done:
            print(label, "· уже применено, оставлена цена из админки")
            continue
        await edit(d, tariffs, t["id"], prices={**t["prices"], "wallet": price})
        await add(d, audit, uid=uid, action=action, target=str(t["id"]))
        changed += 1
        print(
            label,
            "·",
            price // 100,
            "₽",
            f"до скидки {t['discount']}%" if t["discount"] else "",
        )
    return changed


async def restore_list(d, uid):
    """Explicitly restore displayed RUB amounts without changing other currencies."""
    data = prices()
    active = await rows(
        d,
        select(tariffs)
        .where(tariffs.c.enabled, ~tariffs.c.trial)
        .order_by(tariffs.c.id)
        .with_for_update(),
    )
    forever = await d.scalar(select(lifetime_id()))
    expected = {}
    matched = set()
    changed = 0
    for t in active:
        tid = t["id"]
        key = (t["days"], t["devices"]) if t["days"] else (0, 15)
        label = f"#{tid} {t['name']} · {t['days'] or 'Навсегда'} · {t['devices']} устр."
        if key not in data or (not t["days"] and tid != forever):
            print(label, "· вне прайса, без изменений")
            continue
        matched.add(key)
        expected[tid] = target = data[key]
        factor = 100 - t["discount"]
        # The catalog and checkout both truncate discounted prices to kopecks.
        base = (target * 100 + factor - 1) // factor
        old = t["prices"].get("wallet")
        previous = old * factor // 100 if old is not None else None
        print(label, "·", money(previous), "→", money(target))
        if previous == target:
            continue
        await edit(d, tariffs, tid, prices={**t["prices"], "wallet": base})
        await add(
            d, audit, uid=uid, action="restore_rub_price", target=f"{tid}:{old}->{base}"
        )
        changed += 1
    for days, devices in sorted(data.keys() - matched):
        print(
            "Нет активного тарифа:",
            f"{days} дн. · {devices} устр." if days else "Навсегда",
        )
    if not expected:
        raise SystemExit(
            "Нет совпадений. Проверьте раздел «Тарифы» в админке. Изменения отменены."
        )
    cfg = await one(d, settings, settings.c.key == "rub_catalog", lock=True)
    value = {**(cfg.value if cfg else {}), "bot": True, "enabled": True}
    if cfg:
        await edit(d, settings, cfg.id, value=value)
    else:
        await add(d, settings, key="rub_catalog", value=value)
    wallet = await one(d, providers, providers.c.name == "wallet", lock=True)
    if wallet:
        await edit(d, providers, wallet.id, enabled=True)
    else:
        await add(d, providers, name="wallet", enabled=True)
    await add(d, audit, uid=uid, action="verify_rub_catalog", target=str(len(expected)))
    await verify(d, expected)
    return changed


async def verify(d, expected):
    for channel in ("mini", "site"):
        plans = await catalog(d, channel)
        current = {
            t["id"]: t["prices"].get("wallet", 0) * (100 - t["discount"]) // 100
            for t in plans
            if t["id"] in expected
        }
        if current != expected:
            raise RuntimeError(
                f"Цены каталога {channel} расходятся с прайсом, изменения отменены"
            )
    print("Проверено в каталогах бота, Mini App и сайта:", len(expected))


async def main(*, force=False):
    owner = env("ADMIN_IDS", "").split(",")[0].strip()
    if not owner.isdigit():
        raise SystemExit("Проверьте ADMIN_IDS")
    async with db.begin() as d:
        u = await one(d, users, users.c.tg == int(owner), ~users.c.blocked)
        if not u:
            raise SystemExit("Откройте /start с аккаунта владельца")
        changed = await apply_prices(d, u.id, force=force)
    print("Применено цен", changed)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--force",
        action="store_true",
        help="Восстановить итоговые цены из прайса, включить рублёвый каталог и кошелёк в чате",
    )
    asyncio.run(main(force=parser.parse_args().force))
