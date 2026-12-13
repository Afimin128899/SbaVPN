import asyncio
import json
import re

import httpx

from backend.core import cache, env, require


class ProviderError(Exception):
    def __init__(self, code="unavailable", delay=30):
        self.code = code if re.fullmatch("[a-z_]{1,60}", code) else "provider_error"
        self.delay = delay
        super().__init__(self.code)


class HexPartnersClient:
    def __init__(self, transport=None):
        self.transport = transport

    async def call(self, path, method="GET", body=None):
        key = env("HEXPARTNERS_API_KEY")
        if not key:
            raise ProviderError("missing_api_key", 300)
        base = env("HEXPARTNERS_API_URL", "https://api.relayhub.surf")
        require(base == "https://api.relayhub.surf")
        async with httpx.AsyncClient(
            timeout=10,
            transport=self.transport,
            headers={"Authorization": "Bearer " + key},
        ) as client:
            for attempt in range(3):
                if not self.transport:
                    wait = await cache.eval(
                        """local n=redis.call('time')[1]*1000+math.floor(redis.call('time')[2]/1000)
     redis.call('zremrangebyscore',KEYS[1],0,n-60000)
     if redis.call('zcard',KEYS[1])>=58 or redis.call('exists',KEYS[2])==1 then return 1 end
     redis.call('zadd',KEYS[1],n,ARGV[1]);return 0""",
                        2,
                        "hex:rate",
                        "hex:pause",
                        __import__("uuid").uuid4().hex,
                    )
                    if wait:
                        raise ProviderError("rate_limited", 60)
                try:
                    r = await client.request(
                        method, base + "/api/v1/vpn/" + path, json=body
                    )
                    if r.status_code == 429:
                        h = r.headers.get("Retry-After", "60")
                        delay = max(1, int(h)) if h.isdigit() else 60
                        if not self.transport:
                            await cache.set("hex:pause", "1", ex=delay)
                        raise ProviderError("rate_limited", delay)
                    if r.status_code in (401, 403):
                        raise ProviderError("authorization", 600)
                    if r.status_code < 500:
                        data = r.json()
                        if not r.is_success or data.get("success") is False:
                            raise ProviderError(
                                data.get("error_code") or "invalid_response", 300
                            )
                        return data
                except (httpx.HTTPError, ValueError):
                    pass
                if (
                    not (method == "GET" or body and "custom_id" in body)
                    or attempt == 2
                ):
                    break
                await asyncio.sleep(0.3 * 2**attempt)
            raise ProviderError()

    async def cached(self, path):
        v = await cache.get("hex:" + path)
        if v:
            return json.loads(v)
        v = await self.call(path)
        await cache.set("hex:" + path, json.dumps(v), ex=60)
        return v

    async def plans(self):
        return await self.cached("plans")

    async def network(self):
        return await self.cached("network")

    async def balance(self):
        return await self.call("balance")

    async def info(self, sid):
        return (await self.call("subscriptions/" + sid))["subscription"]

    async def operation(self, ref):
        return await self.call("operations/" + ref)

    async def devices(self, sid):
        return (await self.call(f"subscriptions/{sid}/devices"))["devices"]

    async def remove(self, sid, i):
        return await self.call(f"subscriptions/{sid}/devices/{int(i)}", "DELETE")

    async def change(self, sid, action):
        require(
            action
            in (
                "freeze",
                "unfreeze",
                "rotate-link",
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
        b = {"custom_id": o.ref}
        path = "subscriptions"
        if o.renew:
            path += f"/{o.snapshot['remote']}/renew"
        else:
            b["external_user_id"] = f"sba-{o.uid}"
            if o.snapshot["trial"]:
                path += "/trial"
            else:
                b.update(plan_uuid=o.snapshot["plan"], managed_devices=True)
        if not o.snapshot["trial"]:
            b["max_charge_minor"] = o.cost
        return (await self.call(path, "POST", b))["subscription"]

    async def extra(self, sid, ref, days, cap):
        return (
            await self.call(
                f"subscriptions/{sid}/renew-custom",
                "POST",
                dict(custom_id=ref, days=days, max_charge_minor=cap),
            )
        )["subscription"]


hexapi = HexPartnersClient()
