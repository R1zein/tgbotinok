from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from aiogram.filters import CommandObject

from bot.config import load_config
from bot.handlers.start import cmd_start


@pytest.mark.parametrize(("owner", "sender", "allowed"), [
    ("9876543210", 9876543210, True),
    ("9876543210", 123, False),
    ("", 123, False),
])
async def test_esgram_owner_link(monkeypatch, owner, sender, allowed):
    monkeypatch.setenv("BOT_TOKEN", "test-token")
    monkeypatch.setenv("ADMIN_IDS", "123")
    monkeypatch.setenv("ESGRAM_OWNER_ID", owner)
    message = SimpleNamespace(from_user=SimpleNamespace(id=sender), answer=AsyncMock())
    state = AsyncMock()
    await cmd_start(message, AsyncMock(), load_config(),
                    CommandObject(command="start", args="esgram_admin"), state)
    message.answer.assert_awaited_once()
    assert ("reply_markup" in message.answer.await_args.kwargs) == allowed
    assert state.clear.await_count == int(allowed)
