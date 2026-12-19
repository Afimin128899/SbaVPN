import pytest

from backend import admin


@pytest.mark.asyncio
@pytest.mark.parametrize("name,size", [("users", 100), ("tariffs", 50)])
async def test_admin_listing_page_size_and_offset(monkeypatch, name, size):
    async def capture(_db, query):
        return query.compile().params

    monkeypatch.setattr(admin, "rows", capture)
    result = await admin.listing(name, page=2, d=None, u=None)
    assert result["param_1"] == size
    assert result["param_2"] == size * 2
