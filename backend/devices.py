"""Subscription device data safe to expose to its authenticated owner."""

from datetime import UTC, datetime

from fastapi import HTTPException
from sqlalchemy import delete, insert

from backend.access import clear_notice, remember_slots
from backend.core import now, require
from backend.integrations.hexpartners import ProviderError, hexapi
from backend.schema import devices

MAX_DEVICE_ID = (1 << 53) - 1  # Device IDs travel to JS clients as numbers.


def label(value, private):
    if not isinstance(value, str):
        return ""
    value = value.strip()
    if value.isprintable() and value.casefold() not in private:
        return value[:120]
    return ""


def last_seen(value):
    if isinstance(value, str) and len(value) <= 64:
        try:
            stamp = datetime.fromisoformat(value)
            if stamp.tzinfo is not None:
                return stamp.astimezone(UTC).isoformat()
        except (ValueError, OverflowError):
            pass
    return ""


def public_devices(items):
    # A broken upstream payload is not evidence that the subscription has no devices.
    if not isinstance(items, list):
        raise ProviderError("invalid_response")
    result = []
    seen = set()
    for item in items:
        did = item.get("id") if isinstance(item, dict) else None
        if type(did) is not int or not 1 <= did <= MAX_DEVICE_ID or did in seen:
            raise ProviderError("invalid_response")
        seen.add(did)
        private = {
            item[key].strip().casefold()
            for key in ("hwid", "ip")
            if isinstance(item.get(key), str)
        }
        system = label(item.get("os"), private)
        model = label(item.get("model"), private)
        name = (
            label(item.get("name"), private) or model or system or f"Устройство {did}"
        )
        row = dict(id=did, name=name)
        for key, value in (
            ("os", system),
            ("model", model),
            ("last_seen", last_seen(item.get("last_seen"))),
        ):
            if value:
                row[key] = value
        result.append(row)
    return result


def unsupported(sub):
    detail = "Управление устройствами недоступно для этой подписки."
    if sub.transition:
        detail += " Завершите переход на новую сеть и обновите список."
    return HTTPException(409, detail)


async def list_devices(d, sub):
    try:
        result = public_devices(await hexapi.devices(sub.remote))
    except ProviderError as exc:
        if exc.code == "unsupported_for_product":
            raise unsupported(sub) from None
        raise
    await d.execute(delete(devices).where(devices.c.sid == sub.id))
    if result:
        await d.execute(
            insert(devices),
            [
                dict(sid=sub.id, remote=x["id"], name=x["name"], created=now())
                for x in result
            ],
        )
    await remember_slots(sub, len(result))
    return result


async def remove_device(d, sub, device):
    require(1 <= device <= MAX_DEVICE_ID, "Выберите устройство")
    try:
        await hexapi.remove(sub.remote, device)
    except ProviderError as exc:
        if exc.code == "unsupported_for_product":
            raise unsupported(sub) from None
        if exc.code == "device_not_found":
            raise HTTPException(
                404, "Устройство не найдено. Обновите список."
            ) from None
        raise
    await d.execute(
        delete(devices).where(devices.c.sid == sub.id, devices.c.remote == device)
    )
    await clear_notice(sub.id, sub.end)
    # No extra provider status request: a failure there would misreport a successful removal.
    return {}
