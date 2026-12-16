"""Hex reconciliation reads the provider, snapshots locally, and never creates orders."""

import os
from datetime import datetime, timezone
from uuid import uuid4

import httpx
import pytest
import pytest_asyncio
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.schema import CreateSchema, DropSchema

from backend.core import add, count, one
from backend.integrations.hexpartners import HexPartnersClient
from backend.schema import logs, md, orders, subs, tariffs, users
from scripts import reconcile_hex

REMOTE = "01a06315-1270-705a-8d4c-58fea607bf2c"
END = 1800000000


@pytest_asyncio.fixture
async def flow(monkeypatch):
    # Real PostgreSQL, dedicated schema and temporary DB only.
    if (
        os.getenv("APP_ENV") != "test"
        or not reconcile_hex.db.url.database == "sba_test"
    ):
        pytest.skip("run with the disposable PostgreSQL test project")
    # Use the original configured URL, not a prior monkeypatch from another test.
    db = create_async_engine(os.environ["DATABASE_URL"], hide_parameters=True)
    schema = f"reconcile_{uuid4().hex}"
    async with db.begin() as d:
        await d.execute(CreateSchema(schema))
    engine = db.execution_options(schema_translate_map={None: schema})
    monkeypatch.setattr(reconcile_hex, "db", engine)
    monkeypatch.setenv("VPN_API_KEY", "sb_mock")
    async with engine.begin() as d:
        await d.run_sync(md.create_all)
        uid = await add(d, users, tg=42, invite="sample-invite")
        tid = await add(d, tariffs, name="Sample", plan="plan-fixture")
        sid = await add(
            d,
            subs,
            uid=uid,
            tid=tid,
            remote=REMOTE,
            status="active",
            end=END,
            link="never-export-this",
            traffic_cap=10,
            used=3,
            devices=1,
        )
    data = dict(
        subscription_id=REMOTE,
        status="active",
        devices=2,
        telegram_id=42,
        external_user_id=f"sba-{uid}",
        plan_uuid="plan-fixture",
        end_date=datetime.fromtimestamp(END, timezone.utc).isoformat(),
        traffic_limit_bytes=None,
        traffic_used_bytes=9,
        device_enrollment="required",
        subscription_url="never-log-this-either",
    )

    def respond(request):
        assert request.method == "GET"
        assert request.url.path == f"/api/v1/vpn/subscriptions/{REMOTE}"
        if "_error" in data:
            return httpx.Response(
                429, json={"error_code": "rate_limited"}, headers={"Retry-After": "30"}
            )
        return httpx.Response(200, json={"success": True, "subscription": data})

    monkeypatch.setattr(
        reconcile_hex, "hexapi", HexPartnersClient(httpx.MockTransport(respond))
    )
    try:
        yield engine, sid, data
    finally:
        async with db.begin() as d:
            await d.execute(DropSchema(schema, cascade=True))
        await db.dispose()


@pytest.mark.asyncio
async def test_report_and_repair_are_scoped(flow):
    db, sid, _ = flow
    report, status = await reconcile_hex.run(sid)
    assert status == 1
    assert report["rows"] == [
        {"id": sid, "result": "different", "fields": ["devices", "traffic_cap", "used"]}
    ]
    async with db.begin() as d:
        assert (await one(d, subs)).used == 3
        assert await count(d, logs) == 0
    report, status = await reconcile_hex.run(sid, repair=True)
    assert status == 0 and report["rows"][0]["result"] == "repaired_local_quota"
    async with db.begin() as d:
        row = await one(d, subs)
        assert (row.devices, row.used, row.traffic_cap) == (2, 9, 0)
        assert row.status == "active" and row.link == "never-export-this"
        assert await count(d, logs) == 1
        assert await count(d, orders) == 0
    assert (await reconcile_hex.run(sid, repair=True))[1] == 0
    assert "never-log" not in repr(report)


@pytest.mark.asyncio
async def test_does_not_repair_lifecycle_or_identity(flow):
    db, sid, remote = flow
    remote["status"] = "expired"
    report, status = await reconcile_hex.run(sid, repair=True)
    assert status == 1 and report["rows"][0]["result"] == "lifecycle_review_required"
    remote["external_user_id"] = "someone-else"
    report, status = await reconcile_hex.run(sid, repair=True)
    assert status == 1 and report["rows"][0]["result"] == "ownership_or_plan_mismatch"
    async with db.begin() as d:
        assert (await one(d, subs)).status == "active"
        assert await count(d, logs) == 0


@pytest.mark.asyncio
async def test_compare_and_swap_and_provider_backoff(flow):
    db, sid, remote = flow
    async with db.begin() as d:
        local = (
            (
                await d.execute(
                    select(subs, users.c.tg, tariffs.c.plan).select_from(
                        subs.join(users).join(tariffs)
                    )
                )
            )
            .mappings()
            .one()
        )
        await d.execute(update(subs).where(subs.c.id == sid).values(synced=123))
    assert not await reconcile_hex.apply_snapshot(local, {"used": 9})
    remote["_error"] = True
    report, status = await reconcile_hex.run(after=sid - 1)
    assert status == 2 and report["resume_after"] == sid - 1
    assert report["rows"] == [
        {"id": sid, "result": "rate_limited", "retry_after_seconds": 30}
    ]
