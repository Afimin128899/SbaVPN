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


@pytest.mark.asyncio
async def test_report_includes_previous_equal_period(monkeypatch):
    calls = []

    class Database:
        async def execute(self, query, params):
            calls.append(params)
            return []

        async def scalar(self, query):
            return 1

    async def no_fx(_ts):
        return None

    async def forecast(_db, _ts):
        return {}

    monkeypatch.setattr(analytics, "now", lambda: 2_000_000_000)
    monkeypatch.setattr(analytics, "fx_quote", no_fx)
    monkeypatch.setattr(analytics, "provider_forecast", forecast)
    result = await analytics.report(Database(), days=7)
    assert len(calls) == 2
    current, previous = calls
    assert previous["until"] == current["since"]
    assert current["since"] - previous["since"] == current["until"] - current["since"]
    assert result["previous_total"]["registrations"] == 0


def test_csv_export_contains_daily_metrics_and_ruble_totals():
    text = analytics.csv_export(
        {
            "series": [
                {
                    "date": "2026-12-21",
                    "registrations": 2,
                    "visitors": 3,
                    "trials": 1,
                    "converted": 1,
                    "purchases": 1,
                    "renewals": 2,
                    "revenue": {"RUB": {"sales": 1, "gross_minor": 12500}},
                    "topups": {
                        "sbp": {"count": 2, "amount_kopecks": 30000},
                        "xrocket": {"count": 1, "amount_kopecks": 10000},
                    },
                }
            ]
        }
    )
    assert text.startswith("\ufeffДата (UTC);")
    assert "2026-12-21;2;3;1;1;1;2;125.00;1;3;400.00" in text
