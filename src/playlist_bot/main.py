import asyncio
import sys
from pathlib import Path

from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode
from aiogram.exceptions import (
    TelegramNetworkError,
    TelegramRetryAfter,
    TelegramUnauthorizedError,
)
from aiogram.types import BotCommand
from aiogram.utils.token import TokenValidationError

from playlist_bot.bot.handlers import (
    admin,
    errors,
    inline_query,
    playlist,
    song_search,
    start,
    subscription,
    user_stats,
)
from playlist_bot.bot.middlewares.db import DbSessionMiddleware
from playlist_bot.config import get_settings
from playlist_bot.db.models import Base
from playlist_bot.db.session import dispose_engine, get_engine
from playlist_bot.logging_setup import get_logger, setup_logging
from playlist_bot.processing.queue import recover_interrupted_playlists

# Exit code for a missing or rejected BOT_TOKEN. scripts/launcher.py (start.bat,
# start.command) uses it to ask for a new token instead of restarting forever.
EXIT_BAD_TOKEN = 2
BAD_TOKEN_HINT = "Get the token of your bot from @BotFather and put it in BOT_TOKEN in .env"

# Only subscribe to update types the bot actually handles.
# Without this Telegram queues every update type (channel posts, chat member
# events, etc.) which inflates the backlog and wastes getUpdates bandwidth.
ALLOWED_UPDATES = [
    "message",
    "callback_query",
    "inline_query",
    "chosen_inline_result",
]

BOT_COMMANDS = [
    BotCommand(command="start", description="Начать / главное меню"),
    BotCommand(command="help", description="Как пользоваться ботом"),
    BotCommand(command="mystats", description="Моя статистика"),
]


def build_dispatcher() -> Dispatcher:
    dp = Dispatcher()
    dp.update.middleware(DbSessionMiddleware())

    dp.include_router(errors.router)
    dp.include_router(start.router)
    dp.include_router(subscription.router)
    dp.include_router(playlist.router)
    dp.include_router(user_stats.router)
    dp.include_router(admin.router)
    dp.include_router(song_search.router)   # Must come after URL handler
    dp.include_router(inline_query.router)
    return dp


async def _prepare_bot(bot: Bot, drop_pending_updates: bool) -> None:
    logger = get_logger(__name__)
    # A webhook left over from another deployment makes getUpdates fail with
    # "Conflict" forever, so the bot would never see a single message.
    await bot.delete_webhook(drop_pending_updates=drop_pending_updates)
    try:
        await bot.set_my_commands(BOT_COMMANDS)
    except Exception as exc:  # noqa: BLE001 - the command menu is optional.
        logger.warning("set_my_commands_failed", error=str(exc))


async def main() -> int:
    setup_logging()
    logger = get_logger(__name__)
    settings = get_settings()

    if settings.database_url.startswith("sqlite"):
        db_path = settings.database_url.split("///")[-1]
        Path(db_path).parent.mkdir(parents=True, exist_ok=True)

    # Ensure tables exist (Alembic preferred in production)
    engine = get_engine()
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)

    try:
        bot = Bot(
            token=settings.bot_token,
            default=DefaultBotProperties(parse_mode=ParseMode.HTML),
        )
    except TokenValidationError:
        logger.error("bot_token_invalid", hint=BAD_TOKEN_HINT)
        await dispose_engine()
        return EXIT_BAD_TOKEN
    dp = build_dispatcher()

    try:
        username = (await bot.get_me()).username
    except TelegramUnauthorizedError:
        logger.error("bot_token_rejected", hint=BAD_TOKEN_HINT)
        await bot.session.close()
        await dispose_engine()
        return EXIT_BAD_TOKEN
    except TelegramNetworkError as exc:
        logger.warning("bot_get_me_failed", error=str(exc))
        username = None
    logger.info(
        "bot_starting",
        username=username,
        inline_worker=settings.use_inline_worker,
        drop_pending_updates=settings.drop_pending_updates,
    )

    if settings.use_inline_worker:
        # Inline jobs live in this process. Anything that was running when the
        # bot last stopped would otherwise stay "processing" forever and count
        # against the user's limit of active playlists.
        try:
            resumed = await recover_interrupted_playlists()
            if resumed:
                logger.info("interrupted_playlists_resumed", count=resumed)
        except Exception as exc:  # noqa: BLE001 - never block the bot from starting.
            logger.error("interrupted_playlists_recovery_failed", error=str(exc))

    # Retry loop: handles transient DNS glitches, Telegram 429s, and Bad Gateway
    # errors that occur during Telegram's nightly maintenance window (~01:11 UTC).
    drop_pending = settings.drop_pending_updates
    try:
        while True:
            try:
                await _prepare_bot(bot, drop_pending)
                # Only drop the backlog on the very first start, never when the
                # loop restarts polling after a network error.
                drop_pending = False
                await dp.start_polling(
                    bot,
                    allowed_updates=ALLOWED_UPDATES,
                    handle_signals=True,
                )
                break
            except TelegramUnauthorizedError:
                # The token was revoked in @BotFather while the bot was running.
                logger.error("bot_token_rejected", hint=BAD_TOKEN_HINT)
                return EXIT_BAD_TOKEN
            except TelegramRetryAfter as exc:
                # Telegram explicitly told us to wait — honour the retry_after value
                retry_in = max(exc.retry_after, 1)
                logger.warning("bot_rate_limited_retrying", retry_in=retry_in)
                await asyncio.sleep(retry_in)
            except TelegramNetworkError as exc:
                logger.warning("bot_network_error_retrying", error=str(exc), retry_in=3)
                await asyncio.sleep(3)
    finally:
        await bot.session.close()
        await dispose_engine()
    return 0


def run() -> None:
    try:
        code = asyncio.run(main())
    except KeyboardInterrupt:
        # Ctrl+C on Windows arrives as KeyboardInterrupt; stopping is not an error.
        code = 0
    sys.exit(code)


if __name__ == "__main__":
    run()
