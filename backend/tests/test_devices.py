"""Device endpoints with an isolated database and a mocked provider transport."""

from collections import deque
from unittest.mock import AsyncMock

import httpx
import pytest
import pytest_asyncio
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import create_async_engine

from backend.api import app
from backend.core import add, cache, digest, now, rows
from backend.integrations.hexpartners import HexPartnersClient, hexapi
from backend.schema import devices, md, sessions, subs, tariffs, users

pytestmark = pytest.mark.asyncio
OWNER_TOKEN = "o" * 54
OTHER_TOKEN = "x" * 54


@pytest_asyncio.fixture
async def device_flow(monkeypatch):
    engine = create_async_engine("sqlite+aiosqlite://")
    monkeypatch.setattr("backend.api.db", engine)
    monkeypatch.setattr("backend.auth.db", engine)
    monkeypatch.setattr(cache, "incr", AsyncMock(return_value=2))
    monkeypatch.setattr(cache, "get", AsyncMock(return_value=None))
    monkeypatch.setattr(cache, "delete", AsyncMock())
    monkeypatch.setattr(cache, "eval", AsyncMock())
    monkeypatch.setattr(cache, "set", AsyncMock())
    monkeypatch.setenv("DOMAIN", "test.local")
    monkeypatch.setenv("VPN_API_KEY", "sb_mock")
    monkeypatch.setenv("HEXPARTNERS_API_URL", "https://api.relayhub.surf")
    expected = deque()

    def upstream(request):
        path, method, status, data = expected.popleft()
        assert request.url.path == f"/api/v1/vpn/subscriptions/mine/devices{path}"
        assert request.method == method
        return httpx.Response(status, json=data)

    partner = HexPartnersClient(httpx.MockTransport(upstream))
    monkeypatch.setattr(hexapi, "devices", partner.devices)
    monkeypatch.setattr(hexapi, "remove", partner.remove)

    async def subscription(**kw):
        async with engine.begin() as d:
            await d.execute(update(subs).values(**kw))

    try:
        async with engine.begin() as d:
            await d.run_sync(md.create_all)
            for i, token in enumerate((OWNER_TOKEN, OTHER_TOKEN), start=1):
                uid = await add(d, users, tg=i, invite=str(i))
                await add(
                    d,
                    sessions,
                    uid=uid,
                    channel="site",
                    digest=digest(token),
                    expires=now() + 300,
                )
            tid = await add(d, tariffs, name="Тариф", plan="test", days=30)
            sid = await add(
                d, subs, uid=1, tid=tid, remote="mine", status="active", end=now() + 600
            )
            await add(d, devices, sid=sid, remote=8, name="Старая запись")

        async def mirrored():
            async with engine.begin() as d:
                return await rows(
                    d,
                    select(devices.c.remote, devices.c.name).order_by(devices.c.remote),
                )

        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="https://test.local",
            headers={"Origin": "https://test.local", "X-Sba": "site"},
        ) as client:
            yield client, expected, mirrored, f"/api/sub/{sid}", subscription
    finally:
        await engine.dispose()


async def test_device_list_restricted_and_private(device_flow):
    client, expected, mirrored, path, _ = device_flow
    assert (await client.post(f"{path}/devices")).status_code == 401
    client.cookies.set("__Host-sbasite", OTHER_TOKEN)
    assert (await client.post(f"{path}/devices")).status_code == 404
    client.cookies.set("__Host-sbasite", OWNER_TOKEN)
    expected.append(
        (
            "",
            "GET",
            200,
            {
                "devices": [
                    dict(
                        id=7,
                        name="private-hwid",
                        hwid="private-hwid",
                        ip="192.0.2.1",
                        model=" Pixel 9 ",
                        os="Android",
                        os_version="private-os-version",
                        last_seen="2026-09-02T18:40:00+03:00",
                    ),
                    dict(id=9, name="Workstation", last_seen="bad-date"),
                ]
            },
        )
    )
    reply = await client.post(f"{path}/devices")
    assert reply.status_code == 200 and reply.json() == [
        dict(
            id=7,
            name="Pixel 9",
            os="Android",
            model="Pixel 9",
            last_seen="2026-09-02T15:40:00+00:00",
        ),
        dict(id=9, name="Workstation"),
    ]
    assert await mirrored() == [
        dict(remote=7, name="Pixel 9"),
        dict(remote=9, name="Workstation"),
    ]
    expected.append(("", "GET", 200, {"devices": []}))
    reply = await client.post(f"{path}/devices")
    assert reply.status_code == 200 and reply.json() == []
    assert not await mirrored()
    assert not expected


async def test_device_list_does_not_hide_provider_failure(device_flow):
    client, expected, mirrored, path, _ = device_flow
    client.cookies.set("__Host-sbasite", OWNER_TOKEN)
    for upstream, data, status in (
        (409, {"error_code": "unsupported_for_product", "error": "PRIVATE"}, 409),
        (503, {"error_code": "upstream_unavailable", "error": "PRIVATE"}, 503),
        (200, {"missing": []}, 503),
        (200, {"devices": [{"id": 9}, {"id": 9}]}, 503),
        (200, {"devices": [{"id": True, "name": "PRIVATE"}]}, 503),
    ):
        expected.append(("", "GET", upstream, data))
        reply = await client.post(f"{path}/devices")
        assert reply.status_code == status and "PRIVATE" not in reply.text
        assert await mirrored() == [dict(remote=8, name="Старая запись")]
    assert not expected


async def test_device_removal_is_owner_only_and_refreshes_list(device_flow):
    client, expected, mirrored, path, _ = device_flow
    client.cookies.set("__Host-sbasite", OTHER_TOKEN)
    assert (await client.post(f"{path}/remove?device=8")).status_code == 404
    client.cookies.set("__Host-sbasite", OWNER_TOKEN)
    assert (await client.post(f"{path}/remove")).status_code == 400
    expected.append(("/8", "DELETE", 409, {"error_code": "unsupported_for_product"}))
    assert (await client.post(f"{path}/remove?device=8")).status_code == 409
    assert await mirrored() == [dict(remote=8, name="Старая запись")]
    expected.extend(
        (("/8", "DELETE", 200, {"blocked": True}), ("", "GET", 200, {"devices": []}))
    )
    assert (await client.post(f"{path}/remove?device=8")).status_code == 200
    assert not await mirrored()
    assert (await client.post(f"{path}/devices")).json() == []
    assert not expected


@pytest.mark.parametrize(
    "state",
    [
        {"status": "expired"},
        {"status": "frozen"},
        {"status": "unknown"},
        {"end": 0},
        {"end": 1},
    ],
)
async def test_device_management_requires_current_access(
    device_flow, monkeypatch, state
):
    client, expected, mirrored, path, change = device_flow
    client.cookies.set("__Host-sbasite", OWNER_TOKEN)
    await change(**state, transition=True)
    calls = AsyncMock(side_effect=AssertionError("must not reach supplier"))
    for name in ("change", "devices", "remove"):
        monkeypatch.setattr(hexapi, name, calls)
    for action in ("devices", "remove?device=8", "invite", "confirm"):
        reply = await client.post(f"{path}/{action}")
        assert reply.status_code == 409, reply.text
    calls.assert_not_awaited()
    assert await mirrored() == [dict(remote=8, name="Старая запись")]


async def test_transition_device_list_is_read_only(device_flow):
    client, expected, mirrored, path, change = device_flow
    client.cookies.set("__Host-sbasite", OWNER_TOKEN)
    await change(transition=True)
    expected.append(("", "GET", 200, {"devices": [{"id": 8, "name": "Устройство"}]}))
    assert (await client.post(f"{path}/devices")).status_code == 200
    assert (await client.post(f"{path}/remove?device=8")).status_code == 409
    assert await mirrored() == [dict(remote=8, name="Устройство")]
