"""Read-only comparison with HexPartners. Optionally correct one local quota snapshot."""

import argparse
import asyncio
import json
from datetime import datetime
from uuid import UUID

from sqlalchemy import select, update

from backend.core import add, db
from backend.integrations.hexpartners import ProviderError, api_key, hexapi
from backend.schema import logs, subs, tariffs, users

SNAPSHOT = ("status", "end", "transition", "used", "traffic_cap", "devices")
QUOTA = {"used", "traffic_cap", "devices"}


def provider_snapshot(local, remote):
    if not isinstance(remote, dict):
        return "invalid_response", {}
    if (
        remote.get("subscription_id") != local.remote
        or remote.get("external_user_id") != f"sba-{local.uid}"
        or remote.get("telegram_id") not in (None, local.tg)
        or remote.get("plan_uuid") != local.plan
    ):
        return "ownership_or_plan_mismatch", {}
    status = remote.get("status")
    if status not in ("active", "expired", "frozen"):
        return "invalid_response", {}
    values = {"status": status}
    end = remote.get("end_date")
    try:
        if end is not None:
            date = datetime.fromisoformat(end)
            if date.utcoffset() is None:
                return "invalid_response", {}
            values["end"] = int(date.timestamp())
        elif remote.get("is_lifetime") is not True:
            return "invalid_response", {}
    except (TypeError, ValueError, OverflowError):
        return "invalid_response", {}
    enrollment = remote.get("device_enrollment")
    if isinstance(enrollment, str) and enrollment:
        values["transition"] = enrollment == "transition_pending"
    for field, remote_field in (
        ("used", "traffic_used_bytes"),
        ("devices", "devices"),
        ("traffic_cap", "traffic_limit_bytes"),
    ):
        value = remote.get(remote_field)
        if value is None:
            if field == "traffic_cap" and remote_field in remote:
                values[field] = (
                    0  # Explicit null is an unlimited cap, not missing data.
                )
            continue
        if type(value) is not int or not 0 <= value < 2**63:
            return "invalid_response", {}
        values[field] = value
    return "ok", {k: v for k, v in values.items() if v != getattr(local, k)}


async def apply_snapshot(local, delta):
    # Compare-and-swap guards against a webhook, renewal, or worker updating this selection.
    if not delta or not delta.keys() <= QUOTA:
        return False
    async with db.begin() as d:
        result = await d.execute(
            update(subs)
            .where(
                subs.c.id == local.id,
                subs.c.uid == local.uid,
                subs.c.tid == local.tid,
                subs.c.remote == local.remote,
                subs.c.synced == local.synced,
                *(subs.c[k] == getattr(local, k) for k in SNAPSHOT),
                select(tariffs.c.id)
                .where(tariffs.c.id == subs.c.tid, tariffs.c.plan == local.plan)
                .exists(),
                select(users.c.id)
                .where(users.c.id == subs.c.uid, users.c.tg == local.tg)
                .exists(),
            )
            .values(**delta)
        )
        if not result.rowcount:
            return False
        # Audit only a local record number and field names, never links or provider payload.
        await add(
            d,
            logs,
            action="hex_quota_reconcile",
            error=f"local:{local.id}:" + ",".join(sorted(delta)),
        )
    return True


async def run(id=None, after=0, limit=5, repair=False):
    if repair and id is None:
        raise ValueError("A local subscription ID is required for repair")
    q = (
        select(
            subs.c.id,
            subs.c.uid,
            subs.c.tid,
            subs.c.remote,
            subs.c.synced,
            users.c.tg,
            tariffs.c.plan,
            *(subs.c[k] for k in SNAPSHOT),
        )
        .select_from(subs.join(users).join(tariffs))
        .where(subs.c.id > after if id is None else subs.c.id == id)
        .order_by(subs.c.id)
        .limit(limit)
    )
    async with db.connect() as d:
        local_rows = list((await d.execute(q)).mappings())
    if not local_rows and id:
        return {
            "mode": "repair" if repair else "read-only",
            "not_found": True,
            "rows": [],
        }, 2
    records = []
    interrupted = False
    for local in local_rows:
        try:
            if str(UUID(local.remote)) != local.remote:
                raise ValueError
        except ValueError:
            records.append({"id": local.id, "result": "invalid_local_remote_id"})
            continue
        try:
            remote = await hexapi.info(local.remote)
        except ProviderError as exc:
            records.append({"id": local.id, "result": exc.code})
            if exc.code == "subscription_not_found":
                continue
            interrupted = True
            records[-1]["retry_after_seconds"] = exc.delay
            break
        except (KeyError, TypeError):
            records.append({"id": local.id, "result": "invalid_response"})
            interrupted = True
            break
        state, delta = provider_snapshot(local, remote)
        if state == "ok" and delta:
            state = "different"
            if repair:
                if delta.keys() <= QUOTA:
                    state = (
                        "repaired_local_quota"
                        if await apply_snapshot(local, delta)
                        else "changed_concurrently"
                    )
                else:
                    state = "lifecycle_review_required"
        records.append({"id": local.id, "result": state, "fields": sorted(delta)})
    report = {"mode": "repair" if repair else "read-only", "rows": records}
    if records and id is None:
        # Retry the failed row on the next bounded pass, never silently skip it.
        report["resume_after"] = (
            records[-2]["id"]
            if interrupted and len(records) > 1
            else (after if interrupted else records[-1]["id"])
        )
    code = (
        2
        if interrupted
        else int(
            any(r["result"] not in ("ok", "repaired_local_quota") for r in records)
        )
    )
    return report, code


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--id", type=int, help="Local subscription ID, not the provider UUID"
    )
    parser.add_argument("--after-id", type=int, default=0, help="Resume a bounded scan")
    parser.add_argument(
        "--limit", type=int, default=5, choices=range(1, 21), metavar="1..20"
    )
    parser.add_argument(
        "--repair-local",
        action="store_true",
        help="Update local quota fields, requires --id",
    )
    args = parser.parse_args()
    if args.after_id < 0 or (args.id is not None and (args.id < 1 or args.after_id)):
        parser.error("Use a positive --id or a nonnegative --after-id")
    if args.repair_local and args.id is None:
        parser.error("--repair-local requires an explicit --id")
    if not api_key():
        parser.error("VPN_API_KEY is not configured")

    async def execute():
        try:
            report, code = await run(
                args.id, args.after_id, args.limit, args.repair_local
            )
            print(json.dumps(report, ensure_ascii=False))
            return code
        finally:
            await db.dispose()

    return asyncio.run(execute())


if __name__ == "__main__":
    raise SystemExit(main())
