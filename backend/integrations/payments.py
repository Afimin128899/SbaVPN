import hashlib
import hmac
from decimal import Decimal
from typing import Protocol

import httpx
from aiogram import Bot
from aiogram.types import LabeledPrice

from backend.core import env, require

from .hexpartners import ProviderError

currencies = {"stars": "XTR", "card": "RUB", "sbp": "RUB", "usdt": "USDT", "ton": "TON"}
units = {"XTR": 1, "RUB": 100, "USDT": 10**6, "TON": 10**9}


def amount(o):
    return format(Decimal(o.amount) / units[o.currency], "f")


def match(o, value, currency):
    require(
        currency == o.currency and Decimal(str(value)) * units[o.currency] == o.amount,
        "Сумма не совпадает",
        409,
    )


class PaymentProvider(Protocol):
    async def create(self, o) -> tuple[str, str]: ...


class PollingProvider(PaymentProvider, Protocol):
    async def check(self, o) -> tuple[str, int | None]: ...


class Stars:
    async def create(self, o):
        async with Bot(env("BOT_TOKEN")) as bot:
            url = await bot.create_invoice_link(
                title="SbaVPN",
                description=o.snapshot["name"][:200],
                payload=o.ref,
                currency="XTR",
                prices=[LabeledPrice(label="VPN", amount=o.amount)],
                provider_token="",
            )
            return o.ref, url

    # Telegram sends successful_payment via authenticated long polling.


class Yoo:
    async def request(self, path="", **kw):
        async with httpx.AsyncClient(
            timeout=12, auth=(env("SHOP_ID"), env("PAYMENT_API_KEY"))
        ) as client:
            r = await client.request(
                "POST" if kw else "GET",
                "https://api.yookassa.ru/v3/payments" + path,
                **kw,
            )
            if not r.is_success:
                raise ProviderError("yookassa")
            return r.json()

    async def create(self, o):
        v = await self.request(
            headers={"Idempotence-Key": o.ref},
            json=dict(
                amount=dict(value=f"{Decimal(o.amount) / 100:.2f}", currency="RUB"),
                capture=True,
                confirmation=dict(
                    type="redirect", return_url="https://" + env("DOMAIN") + "/#history"
                ),
                payment_method_data=dict(
                    type="sbp" if o.method == "sbp" else "bank_card"
                ),
                metadata=dict(order=o.ref),
                description="SbaVPN " + o.ref,
            ),
        )
        return v["id"], v["confirmation"]["confirmation_url"]

    async def check(self, o):
        v = await self.request("/" + o.provider_id)
        require(v["id"] == o.provider_id and v["metadata"]["order"] == o.ref)
        match(o, **v["amount"])
        fee = (
            o.amount - int(Decimal(v["income_amount"]["value"]) * 100)
            if (v.get("income_amount") or {}).get("currency") == "RUB"
            else None
        )
        if v["status"] == "succeeded" and v["paid"]:
            return "paid", fee
        return ("cancelled" if v["status"] == "canceled" else "pending"), None


class Crypto:
    def verify(self, raw, signature):
        token = env("CRYPTO_TOKEN")
        require(
            token
            and hmac.compare_digest(
                hmac.new(
                    hashlib.sha256(token.encode()).digest(), raw, "sha256"
                ).hexdigest(),
                signature,
            ),
            "Подпись отклонена",
            403,
        )

    async def request(self, path, **params):
        async with httpx.AsyncClient(timeout=12) as client:
            r = await client.post(
                "https://pay.crypt.bot/api/" + path,
                headers={"Crypto-Pay-API-Token": env("CRYPTO_TOKEN")},
                json=params,
            )
            if not r.is_success or not r.json()["ok"]:
                raise ProviderError("crypto_pay")
            return r.json()["result"]

    async def create(self, o):
        v = await self.request(
            "createInvoice",
            asset=o.currency,
            amount=amount(o),
            payload=o.ref,
            expires_in=1800,
        )
        return str(v["invoice_id"]), v["web_app_invoice_url"]

    async def check(self, o):
        v = (await self.request("getInvoices", invoice_ids=o.provider_id))["items"][0]
        require(str(v["invoice_id"]) == o.provider_id and v["payload"] == o.ref)
        match(o, v["amount"], v["asset"])
        return v["status"], int(Decimal(v["fee_amount"]) * units[o.currency]) if v.get(
            "fee_asset"
        ) == o.currency and v.get("fee_amount") else None


adapters = {
    "stars": Stars(),
    "sbp": Yoo(),
    "card": Yoo(),
    "usdt": Crypto(),
    "ton": Crypto(),
}


def configured(m):
    return bool(
        env("BOT_TOKEN")
        if m == "stars"
        else env("SHOP_ID") and env("PAYMENT_API_KEY")
        if m in ("sbp", "card")
        else env("CRYPTO_TOKEN")
    )
