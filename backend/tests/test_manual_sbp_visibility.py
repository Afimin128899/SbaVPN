"""Manual SBP remains discoverable without allowing unreviewable payments."""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from bot import rubles


@pytest.mark.asyncio
@pytest.mark.parametrize("owners", [[], [1]])
async def test_manual_sbp_has_consistent_name(monkeypatch, owners):
    monkeypatch.setattr(rubles, "operators", AsyncMock(return_value=owners))
    monkeypatch.setattr(rubles, "funding_options", AsyncMock(return_value=[]))
    monkeypatch.setattr(rubles, "setting", AsyncMock(return_value={}))
    assert (await rubles.channels(None, 2))["sbprub"] == "СБП, вручную"


@pytest.mark.asyncio
async def test_no_operator_explains_unavailability_without_accepting_amount(monkeypatch):
    monkeypatch.setattr(rubles, "enabled", AsyncMock(return_value=True))
    monkeypatch.setattr(rubles, "minimum_rub", AsyncMock(return_value=10))
    monkeypatch.setattr(rubles, "operators", AsyncMock(return_value=[]))
    monkeypatch.setattr(rubles, "funding_options", AsyncMock(return_value=[]))
    monkeypatch.setattr(rubles, "setting", AsyncMock(return_value={}))
    _, text, buttons, _, _ = await rubles.screen(
        None, SimpleNamespace(id=1), "amount", ["sbprub"]
    )
    assert "администратора" in text
    keys = [b.callback_data for row in buttons for b in row]
    assert "paysupport" in keys
    assert not any(key.startswith(("sbprub:", "sbpcreate:", "customrub:")) for key in keys)


@pytest.mark.asyncio
async def test_manual_sbp_with_operator_still_offers_request(monkeypatch):
    monkeypatch.setattr(rubles, "enabled", AsyncMock(return_value=True))
    monkeypatch.setattr(rubles, "minimum_rub", AsyncMock(return_value=10))
    monkeypatch.setattr(rubles, "operators", AsyncMock(return_value=[2]))
    title, text, buttons, _, _ = await rubles.screen(
        None, SimpleNamespace(id=1), "sbprub", ["100"]
    )
    assert title == "СБП, вручную"
    assert "дождитесь проверки" in text
    assert buttons[0][0].callback_data == "sbpcreate:100"


@pytest.mark.asyncio
async def test_manual_sbp_without_operator_cannot_bypass_picker(monkeypatch):
    from fastapi import HTTPException

    monkeypatch.setattr(rubles, "enabled", AsyncMock(return_value=True))
    monkeypatch.setattr(rubles, "minimum_rub", AsyncMock(return_value=10))
    monkeypatch.setattr(rubles, "operators", AsyncMock(return_value=[]))
    with pytest.raises(HTTPException, match="администратора"):
        await rubles.screen(None, SimpleNamespace(id=1), "sbprub", ["100"])
