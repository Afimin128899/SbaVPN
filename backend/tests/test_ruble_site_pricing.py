import pytest
from fastapi import HTTPException

from backend.site_pricing import SitePricing, missing_keys, sale_prices


def test_wallet_pricing_requires_a_manual_rate():
    policy = SitePricing(methods=["wallet"], markup=20)
    with pytest.raises(HTTPException, match="расчётный курс"):
        sale_prices(199, policy)
    policy = SitePricing(methods=["wallet", "lave"], markup=20, rub_per_usd="90.1234")
    assert sale_prices(199, policy) == {"wallet": 21522, "lave": 239}


def test_wallet_setup_uses_admin_invoice_without_static_requisites(monkeypatch):
    monkeypatch.delenv("SBP_INSTRUCTIONS", raising=False)
    assert missing_keys("wallet") == []
    monkeypatch.setenv("SBP_INSTRUCTIONS", "test fixture")
    assert missing_keys("wallet") == []
