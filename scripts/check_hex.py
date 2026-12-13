"""Read-only checks on a separate sandbox account, no subscription creation."""

import asyncio

from backend.core import env
from backend.integrations.hexpartners import hexapi


async def main():
    if not env("HEXPARTNERS_API_KEY", "").startswith("sb_"):
        raise SystemExit("Требуется ключ песочницы sb_")
    plans = await hexapi.plans()
    balance = await hexapi.balance()
    print(
        "Тарифов", len(plans["plans"]), "Депозит в центах", balance["spendable_minor"]
    )


if __name__ == "__main__":
    asyncio.run(main())
