import asyncio
import hashlib
import json
import logging
import re
from uuid import UUID

import httpx

from backend.core import cache, env, require


def api_key():
    return env("VPN_API_KEY") or env("HEXPARTNERS_API_KEY", "")


def sandbox():
    return api_key().startswith("sb_")


def purchase(ref, uid, cost, snapshot, telegram=None):
    body = {"custom_id": ref}
    path = "subscriptions"
    if snapshot.get("remote"):
        path += f"/{snapshot['remote']}/renew"
    else:
        body["external_user_id"] = f"sba-{uid}"
        if telegram and env("VPN_BOT_ID"):
            try:
                body.update(telegram_id=telegram, bot_id=str(UUID(env("VPN_BOT_ID"))))
            except ValueError:
                raise ProviderError("invalid_bot_id") from None
        if snapshot["trial"]:
            path += "/trial"
        else:
            body["plan_uuid"] = snapshot["plan"]
            if not sandbox() and not snapshot.get("lifetime"):
                body["managed_devices"] = True
    if not snapshot["trial"]:
        body["max_charge_minor"] = cost
    return dict(path=path, body=body, sandbox=sandbox())


class ProviderError(Exception):
    def __init__(self, code="unavailable", delay=30):
        self.code = (
            code
            if isinstance(code, str) and re.fullmatch("[a-z_]{1,60}", code)
            else "provider_error"
        )
        self.delay = delay
        super().__init__(self.code)

    @property
    def public(self):
        return {
            "insufficient_balance": "Продажи временно приостановлены. Если заказ оплачен, повторно платить не нужно.",
            "rate_limited": f"Слишком много запросов. Повторите через {self.delay} с.",
            "operation_in_progress": "Заказ ещё обрабатывается. Не оплачивайте его повторно.",
            "operation_unknown": "Уточняем статус заказа. Не платите повторно, обратитесь в поддержку.",
            "max_charge_exceeded": "Стоимость изменилась. Если вы уже оплатили заказ, обратитесь в поддержку.",
            "managed_devices_required": "Для тарифа требуется обновление настроек устройств. Обратитесь в поддержку.",
            "unsupported_for_product": "Действие недоступно для подписки. Проверьте переход на новую сеть в разделе устройств.",
            "trial_channel_required": "Для пробного доступа нужна подписка на канал. Уточните условия в поддержке.",
            "external_user_conflict": "Аккаунт Telegram уже связан с другой учётной записью. Напишите в поддержку.",
            "special_plan_not_renewable": "Этот тариф нельзя продлить. Выберите новую подписку.",
        }.get(
            self.code,
            "Сервис временно недоступен. Попробуйте позже или напишите в поддержку.",
        )


class HexPartnersClient:
    def __init__(self, transport=None):
        self.transport = transport

    async def call(self, path, method="GET", body=None, *, simulate=None):
        key = api_key()
        prefix = "hex:" + hashlib.sha256(key.encode()).hexdigest()[:16] + ":"
        if not key:
            raise ProviderError("missing_api_key", 300)
        base = env("HEXPARTNERS_API_URL", "https://api.relayhub.surf")
        require(base == "https://api.relayhub.surf")
        headers = {"Authorization": "Bearer " + key}
        if simulate:
            require(
                sandbox()
                and method == "POST"
                and simulate
                in ("lost_response", "upstream_unavailable", "slow", "in_progress"),
                "Имитация доступна только в песочнице.",
            )
            headers["X-Sandbox-Simulate"] = simulate
        async with httpx.AsyncClient(
            timeout=10,
            transport=self.transport,
            headers=headers,
        ) as client:
            for attempt in range(3):
                if not self.transport:
                    wait = await cache.eval(
                        """local pause=redis.call('pttl',KEYS[2])
     if pause>=0 then return math.max(1,math.ceil(pause/1000)) end
     local t=redis.call('time')
     local n=t[1]*1000+math.floor(t[2]/1000)
     redis.call('zremrangebyscore',KEYS[1],0,n-60000)
     if redis.call('zcard',KEYS[1])>=58 then
       local oldest=redis.call('zrange',KEYS[1],0,0,'WITHSCORES')
       return math.max(1,math.ceil((tonumber(oldest[2])+60000-n)/1000))
     end
     redis.call('zadd',KEYS[1],n,ARGV[1])
     redis.call('pexpire',KEYS[1],60000)
     return 0""",
                        2,
                        prefix + "rate",
                        prefix + "pause",
                        __import__("uuid").uuid4().hex,
                    )
                    if wait:
                        raise ProviderError("rate_limited", wait)
                try:
                    r = await client.request(
                        method, base + "/api/v1/vpn/" + path, json=body
                    )
                    rid = r.headers.get("X-Request-ID", "")
                    if re.fullmatch(r"[a-zA-Z0-9._:-]{1,128}", rid):
                        logging.getLogger("uvicorn.error").info(
                            "VPN HTTP %s request_id=%s", r.status_code, rid
                        )
                    try:
                        data = r.json()
                    except ValueError:
                        data = {} if not r.is_success or r.status_code == 204 else None
                    if (
                        r.is_success
                        and isinstance(data, dict)
                        and data.get("success") is not False
                    ):
                        return data
                    code = data.get("error_code") if isinstance(data, dict) else None
                    h = r.headers.get("Retry-After", "")
                    delay = int(h) if h.isascii() and h.isdigit() and len(h) < 10 else 0
                    if r.status_code == 429:
                        delay = max(1, delay or 60)
                        if not self.transport:
                            # Concurrent 429s must not shorten a longer provider cooldown.
                            delay = await cache.eval(
                                """local ms=tonumber(ARGV[1])*1000
     local existing=redis.call('pttl',KEYS[1])
     if existing<ms then
       redis.call('psetex',KEYS[1],ms,'1')
     end
     return math.ceil(math.max(ms,existing)/1000)""",
                                1,
                                prefix + "pause",
                                delay,
                            )
                        if method == "GET" and attempt < 2 and delay <= 2:
                            await asyncio.sleep(delay)
                            continue
                        raise ProviderError("rate_limited", delay)
                    if r.status_code in (401, 403):
                        raise ProviderError(code or "authorization", 600)
                    if r.status_code < 500:
                        raise ProviderError(
                            code or "invalid_response",
                            1 if code == "operation_in_progress" else 300,
                        )
                    error = ProviderError(code or "unavailable", delay or 5)
                except httpx.HTTPError:
                    delay = 0
                    error = ProviderError("unavailable", 2)
                if method != "GET" or attempt == 2 or delay > 2:
                    raise error
                await asyncio.sleep(max(delay, 0.3 * 2**attempt))

    async def money(self, path, body, *, simulate=None):
        ref = body["custom_id"]

        async def lookup():
            try:
                op = (await self.operation(ref)).get("operation") or {}
            except ProviderError as e:
                if e.code == "operation_not_found":
                    return None
                raise
            if op.get("custom_id") != ref:
                raise ProviderError("operation_unknown", 600)
            status = op.get("status")
            if status == "done" and isinstance(op.get("result"), dict):
                return op["result"]
            if status == "failed":
                return None
            if status == "in_progress":
                raise ProviderError("operation_in_progress", 1)
            raise ProviderError("operation_unknown", 600)

        prior = await lookup()
        if prior is not None:
            return prior
        try:
            return await self.call(path, "POST", body, simulate=simulate)
        except ProviderError as exc:
            if exc.code not in (
                "unavailable",
                "operation_in_progress",
                "upstream_unavailable",
                "invalid_response",
            ):
                raise
            result = await lookup()
            if result is None:
                raise
            return result

    async def cached(self, path):
        key = "hex:" + hashlib.sha256(api_key().encode()).hexdigest()[:16] + ":" + path
        v = await cache.get(key)
        if v:
            return json.loads(v)
        v = await self.call(path)
        await cache.set(key, json.dumps(v), ex=60)
        return v

    async def plans(self):
        return await self.cached("plans")

    async def network(self):
        return await self.cached("network")

    async def balance(self):
        return await self.call("balance")

    async def info(self, sid):
        sub = (await self.call("subscriptions/" + sid)).get("subscription")
        if not isinstance(sub, dict) or sub.get("subscription_id") != sid:
            raise ProviderError("invalid_response")
        return sub

    async def operation(self, ref):
        return await self.call("operations/" + ref)

    async def by_telegram(self, tg, offset=0):
        return await self.call(
            f"subscriptions?telegram_id={int(tg)}&offset={int(offset)}"
        )

    async def link_client(self, uid, tg):
        return await self.call(
            "clients/link",
            "POST",
            dict(external_user_id=f"sba-{uid}", telegram_id=int(tg)),
        )

    async def upgrade_quote(self, sid, new_plan_uuid):
        return await self.call(
            f"subscriptions/{sid}/upgrade-quote?new_plan_uuid={UUID(new_plan_uuid)}"
        )

    async def upgrade(self, sid, new_plan_uuid, ref, cap):
        return await self.money(
            f"subscriptions/{sid}/upgrade",
            dict(
                custom_id=ref,
                new_plan_uuid=str(UUID(new_plan_uuid)),
                max_charge_minor=cap,
            ),
        )

    async def traffic(self, sid, gb, ref, cap):
        require(type(gb) is int and gb > 0)
        return await self.money(
            f"subscriptions/{sid}/traffic",
            dict(custom_id=ref, gb=gb, max_charge_minor=cap),
        )

    async def devices(self, sid):
        response = await self.call(f"subscriptions/{sid}/devices")
        items = response.get("devices")
        if response.get("subscription_id", sid) != sid or not isinstance(items, list):
            raise ProviderError("invalid_response")
        return items

    async def remove(self, sid, i):
        return await self.call(f"subscriptions/{sid}/devices/{int(i)}", "DELETE")

    async def change(self, sid, action):
        require(
            action
            in (
                "freeze",
                "unfreeze",
                "device-enrollment",
                "device-enrollment/confirm",
            )
        )
        return await self.call(f"subscriptions/{sid}/{action}", "POST")

    async def quote(self, sid, days=0):
        return (
            await self.call(
                f"subscriptions/{sid}/renew-quote" + (f"?days={days}" if days else "")
            )
        )["charge_minor"]

    async def issue(self, o):
        req = o.snapshot.get("vpn_request")
        if not req:
            req = purchase(o.ref, o.uid, o.cost, o.snapshot)
            # Legacy requests always included this flag even on the test stand.
            if req["path"] == "subscriptions":
                req["body"]["managed_devices"] = True
        if req["sandbox"] != sandbox() or req["body"]["custom_id"] != o.ref:
            raise ProviderError("environment_mismatch", 600)
        result = await self.money(req["path"], req["body"])
        if result.get("custom_id", o.ref) != o.ref or not isinstance(
            result.get("subscription"), dict
        ):
            raise ProviderError("invalid_response")
        sub = dict(result["subscription"])
        if "charged_minor" in result:
            sub["_charge"] = result["charged_minor"]
            sub["_balance"] = result.get("balance_after_minor")
        return sub

    async def advance(self, sid, hours):
        require(sandbox() and type(hours) is int and hours > 0)
        return await self.call(
            f"sandbox/subscriptions/{sid}/advance", "POST", {"hours": hours}
        )

    async def extra(self, sid, ref, days, cap):
        require(3 <= days <= 360)
        return (
            await self.money(
                f"subscriptions/{sid}/renew-custom",
                dict(custom_id=ref, days=days, max_charge_minor=cap),
            )
        )["subscription"]


hexapi = HexPartnersClient()
