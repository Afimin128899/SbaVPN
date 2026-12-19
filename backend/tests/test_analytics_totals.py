import pytest

from backend import analytics


@pytest.mark.asyncio
async def test_report_includes_current_registered_users_independent_of_period(monkeypatch):
    class Database:
        async def execute(self, query, params):
            return []

        async def scalar(self, query):
            return 42

    async def no_fx(_ts):
        return None

    async def forecast(_db, _ts):
        return {}

    monkeypatch.setattr(analytics, "fx_quote", no_fx)
    monkeypatch.setattr(analytics, "provider_forecast", forecast)
    report = await analytics.report(Database(), days=7)
    assert report["registered_users"] == 42
    assert report["total"]["registrations"] == 0
