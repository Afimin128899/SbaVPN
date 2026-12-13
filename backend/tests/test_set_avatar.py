from io import BytesIO
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from aiogram.types import InputProfilePhotoStatic
from PIL import Image

from scripts import set_avatar


@pytest.fixture
def bot(monkeypatch):
    client = AsyncMock()
    client.__aenter__.return_value = client
    client.get_me.return_value = SimpleNamespace(username="FixtureBot")
    client.set_my_profile_photo.return_value = True
    monkeypatch.setattr(set_avatar, "Bot", lambda token: client)
    monkeypatch.setenv("BOT_USERNAME", "@fixturebot")
    monkeypatch.setenv("BOT_TOKEN", "test-token")
    return client


@pytest.mark.asyncio
async def test_avatar_upload(bot, capsys):
    await set_avatar.main()
    bot.set_my_profile_photo.assert_awaited_once()
    photo = bot.set_my_profile_photo.await_args.kwargs["photo"]
    assert isinstance(photo, InputProfilePhotoStatic)
    assert photo.photo.filename == "avatar.jpg"
    assert set_avatar.AVATAR.name == "01_avatar.png"
    with Image.open(BytesIO(photo.photo.data)) as sent:
        assert sent.format == "JPEG"
        assert sent.size == (2048, 2048)
        sent.verify()
    assert "@FixtureBot" in capsys.readouterr().out


@pytest.mark.asyncio
async def test_avatar_wrong_bot(bot):
    bot.get_me.return_value = SimpleNamespace(username="DifferentBot")
    with pytest.raises(SystemExit, match="BOT_USERNAME"):
        await set_avatar.main()
    bot.set_my_profile_photo.assert_not_awaited()


@pytest.mark.asyncio
async def test_avatar_no_credentials(bot, monkeypatch):
    monkeypatch.delenv("BOT_TOKEN")
    with pytest.raises(SystemExit, match="BOT_TOKEN"):
        await set_avatar.main()
    bot.get_me.assert_not_awaited()


@pytest.mark.asyncio
async def test_avatar_unknown_outcome_redacts_error(bot):
    bot.set_my_profile_photo.side_effect = TimeoutError("test-token")
    with pytest.raises(SystemExit, match="TimeoutError") as error:
        await set_avatar.main()
    assert "test-token" not in str(error.value)
    bot.set_my_profile_photo.assert_awaited_once()
