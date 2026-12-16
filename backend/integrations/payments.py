import hashlib
import hmac
import json
from decimal import Decimal
from typing import Protocol

import httpx
from aiogram import Bot
from aiogram.types import LabeledPrice

from backend.core import env, now, require

from .hexpartners import ProviderError, sandbox

currencies = {
    "stars": "XTR",
    "wallet": "RUB",
    "xrocket": "USDT",
    "lave": "USD",
    "usdt": "USDT",
    "ton": "TON",
}
units = {"XTR": 1, "RUB": 100, "USD": 100, "USDT": 10**6, "TON": 10**9}


def amount(o):
    return format(Decimal(o.amount) / units[o.currency], "f")


def match(o, value, currency):
    try:
        n = Decimal(str(value))
        valid = n.is_finite() and n * units[o.currency] == o.amount
    except (ArithmeticError, KeyError, ValueError):
        valid = False
    require(currency == o.currency and valid, "Сумма не совпадает", 409)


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


def verify_callback(kind, headers, raw):
    x = kind == "xrocket"
    secret = env("XROCKET_WEBHOOK_SECRET" if x else "LAVE_WEBHOOK_SECRET")
    ts = headers.get("signature-timestamp" if x else "x-lavepay-timestamp", "")
    given = headers.get("signature" if x else "x-lavepay-signature", "")
    require(
        secret
        and ts.isascii()
        and ts.isdigit()
        and len(ts) <= 13
        and abs(now() - int(ts) // (1000 if x else 1)) <= 300
        and (not x or headers.get("signature-version") == "v1"),
        "Некорректная подпись",
        401,
    )
    expected = ("" if x else "v1=") + hmac.new(
        secret.encode(), ts.encode() + b"." + raw, "sha256"
    ).hexdigest()
    require(
        given.isascii() and hmac.compare_digest(expected, given),
        "Некорректная подпись",
        401,
    )
    event = json.loads(raw)
    if x:
        if (
            event.get("type") != "invoice"
            or event["data"].get("event") != "invoice_status_changed"
        ):
            return None
        return event["data"]["invoice"]["id"]
    if event.get("type") not in (
        "invoice.paid",
        "invoice.expired",
        "invoice.cancelled",
    ):
        return None
    return event["data"]["id"]


class XRocket:
    async def request(self, path, body=None, **params):
        base = (
            "https://pay.api.testnet.xrocket.exchange"
            if env("XROCKET_TESTNET") == "1"
            else "https://pay.api.xrocket.exchange"
        )
        async with httpx.AsyncClient(timeout=12) as client:
            r = await client.request(
                "POST" if body else "GET",
                base + "/api/v1/" + path,
                params=params,
                json=body,
                headers={"Authorization": "Bearer " + env("XROCKET_TOKEN")},
            )
            if not r.is_success:
                if (
                    body
                    and r.status_code in (400, 409)
                    and "client_id_already_taken" in r.text
                ):
                    return await self.request(
                        "invoice", clientInvoiceId=body["clientInvoiceId"]
                    )
                raise ProviderError("xrocket")
            return r.json()

    def validate(self, o, v):
        require(v["clientInvoiceId"] == o.ref)
        match(o, v["priceAmount"], v["priceCurrency"])

    async def create(self, o):
        v = await self.request(
            "invoices",
            dict(
                clientInvoiceId=o.ref,
                priceAmount=amount(o),
                priceCurrency="USDT",
                expiresIn=1800000,
                description="SbaVPN " + o.ref,
            ),
        )
        self.validate(o, v)
        return str(v["id"]), v["links"]["telegramBotLink"]

    async def check(self, o):
        v = await self.request("invoice", invoiceId=o.provider_id)
        require(str(v["id"]) == o.provider_id)
        self.validate(o, v)
        return v["status"], None


class LavePay:
    async def request(self, path, body=None):
        host = env("LAVE_HOST") or "laveshka.io"
        require(host in ("laveshka.io", "laveshka.org"))
        async with httpx.AsyncClient(timeout=12) as client:
            r = await client.request(
                "POST" if body else "GET",
                "https://" + host + "/merchant/v1/" + path,
                json=body,
                headers={"X-Api-Key": env("LAVE_API_KEY")},
            )
            if not r.is_success or not r.json().get("ok"):
                raise ProviderError("lavepay")
            return r.json()["data"]

    def validate(self, o, v):
        require(v["order_id"] == o.ref)
        match(o, v["face_amount"], v["currency"])

    async def create(self, o):
        v = await self.request(
            "invoices",
            dict(
                amount=f"{Decimal(o.amount) / 100:.2f}",
                currency="USD",
                order_id=o.ref,
                description="SbaVPN " + o.ref,
                ttl=1800,
            ),
        )
        self.validate(o, v)
        return v["id"], v["pay_url"]

    async def check(self, o):
        v = await self.request("invoices/" + o.provider_id)
        require(v["id"] == o.provider_id)
        self.validate(o, v)
        return v["status"], int(Decimal(v["fee"]) * 100) if v.get(
            "fee"
        ) is not None else None


class Crypto:
    def verify(self, raw, signature):
        token = env("CRYPTO_TOKEN")
        require(
            token
            and signature.isascii()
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
        self.validate(o, v)
        return str(v["invoice_id"]), v["web_app_invoice_url"]

    def validate(self, o, invoice):
        require(invoice.get("payload") == o.ref)
        match(o, invoice.get("amount"), invoice.get("asset"))

    async def check(self, o):
        result = await self.request("getInvoices", invoice_ids=o.provider_id)
        # Crypto Pay wraps the invoices in "items"; accept the documented array too.
        invoices = result.get("items") if isinstance(result, dict) else result
        if not isinstance(invoices, list) or len(invoices) != 1:
            raise ProviderError("crypto_invoice_unavailable", 300)
        v = invoices[0]
        require(str(v["invoice_id"]) == o.provider_id)
        self.validate(o, v)
        return v["status"], int(Decimal(v["fee_amount"]) * units[o.currency]) if v.get(
            "fee_asset"
        ) == o.currency and v.get("fee_amount") else None


adapters = {
    "stars": Stars(),
    "usdt": Crypto(),
    "ton": Crypto(),
    "xrocket": XRocket(),
    "lave": LavePay(),
}


def configured(m):
    if m == "xrocket" and env("XROCKET_TESTNET") == "1" and not sandbox():
        return False
    if m == "wallet":
        return True
    key = {
        "stars": "BOT_TOKEN",
        "usdt": "CRYPTO_TOKEN",
        "ton": "CRYPTO_TOKEN",
        "xrocket": "XROCKET_TOKEN",
        "lave": "LAVE_API_KEY",
    }.get(m)
    return bool(key and env(key))
