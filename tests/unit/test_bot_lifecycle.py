import asyncio
import pytest
from unittest.mock import AsyncMock

from src.backend.config.settings import Config
from src.backend.core.bot import TradingBot


@pytest.fixture
async def bot_instance():
    config = Config()
    config.DB_PATH = ":memory:"
    config.DISCORD_ENABLED = False
    config.DISCORD_BOT_TOKEN = ""
    bot = TradingBot(config)
    yield bot
    try:
        await bot.binance_client.close()
    except Exception:
        pass
    try:
        await bot.llm_client.close()
    except Exception:
        pass


@pytest.mark.asyncio
async def test_spawn_background_task_auto_discard(bot_instance):
    """Verify that background tasks are automatically discarded upon completion."""
    async def quick_task():
        await asyncio.sleep(0.01)
        return "done"

    task = bot_instance._spawn_background_task(quick_task())
    assert task in bot_instance._background_tasks

    await task
    # Wait one tick for done_callback to fire
    await asyncio.sleep(0.01)
    assert task not in bot_instance._background_tasks


@pytest.mark.asyncio
async def test_bot_stop_cancels_and_awaits_pending_tasks(bot_instance):
    """Verify that stop() cleanly cancels and awaits all remaining background tasks."""
    task_cancelled = False

    async def long_running_task():
        nonlocal task_cancelled
        try:
            await asyncio.sleep(100.0)
        except asyncio.CancelledError:
            task_cancelled = True
            raise

    task = bot_instance._spawn_background_task(long_running_task())
    assert task in bot_instance._background_tasks

    # Mock external network alerts to avoid live network calls during stop()
    bot_instance.data_fetcher.stop = AsyncMock()
    bot_instance.discord_notifier.close = AsyncMock()
    bot_instance.discord_notifier.send_system_down_alert = AsyncMock()

    await bot_instance.stop(reason="Unit test shutdown")

    assert task_cancelled is True
    assert task.done()
    assert bot_instance.running is False
