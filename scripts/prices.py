"""One-time owner price import, with no external requests."""

import asyncio
import csv
from collections import defaultdict
from hashlib import sha256
from pathlib import Path

from sqlalchemy import select

from backend.core import add, db, edit, env, one, rows
from backend.schema import audit, tariffs, users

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


async def apply_prices(d, uid):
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


async def main():
    owner = env("ADMIN_IDS", "").split(",")[0].strip()
    if not owner.isdigit():
        raise SystemExit("Проверьте ADMIN_IDS")
    async with db.begin() as d:
        u = await one(d, users, users.c.tg == int(owner), ~users.c.blocked)
        if not u:
            raise SystemExit("Откройте /start с аккаунта владельца")
        changed = await apply_prices(d, u.id)
    print("Применено цен", changed)


if __name__ == "__main__":
    asyncio.run(main())
