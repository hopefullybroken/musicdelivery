"""Last-resort error handler.

Without it an exception inside any handler is only logged by aiogram and the
user gets no reply at all, which looks like the bot ignoring the command.
"""
from aiogram import Router
from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError
from aiogram.types import ErrorEvent

from playlist_bot.logging_setup import get_logger

router = Router()
logger = get_logger(__name__)

GENERIC_ERROR_TEXT = "⚠️ Что-то пошло не так. Попробуй ещё раз через минуту."

# Errors that are expected in normal use and need no reply.
_SILENT_ERRORS = (
    "message is not modified",
    "query is too old",
    "query id is invalid",
    "message to edit not found",
)


@router.errors()
async def on_error(event: ErrorEvent) -> bool:
    exc = event.exception
    update = event.update

    if isinstance(exc, TelegramBadRequest) and any(
        text in str(exc).lower() for text in _SILENT_ERRORS
    ):
        logger.debug("telegram_ignored_error", error=str(exc))
        return True

    logger.error(
        "handler_failed",
        update_id=update.update_id,
        update_type=update.event_type,
        error=f"{type(exc).__name__}: {exc}",
        exc_info=exc,
    )

    if isinstance(exc, TelegramForbiddenError):
        return True  # The user blocked the bot; there is nobody to reply to.

    try:
        if update.message is not None:
            await update.message.answer(GENERIC_ERROR_TEXT)
        elif update.callback_query is not None:
            await update.callback_query.answer(GENERIC_ERROR_TEXT, show_alert=True)
    except Exception as reply_exc:
        logger.debug("error_reply_failed", error=str(reply_exc))
    return True
