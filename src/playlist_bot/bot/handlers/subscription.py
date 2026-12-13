from aiogram import F, Router
from aiogram.types import CallbackQuery
from sqlalchemy.ext.asyncio import AsyncSession

from playlist_bot.bot.keyboards import main_menu_keyboard
from playlist_bot.bot.messages import SUBSCRIPTION_FAIL, SUBSCRIPTION_OK
from playlist_bot.bot.subscription import check_channel_subscription
from playlist_bot.db.repository import UserRepository
from playlist_bot.logging_setup import get_logger

router = Router()
logger = get_logger(__name__)


@router.callback_query(F.data == "check_subscription")
async def check_subscription_callback(callback: CallbackQuery, session: AsyncSession) -> None:
    subscribed = await check_channel_subscription(
        callback.bot, callback.from_user.id, use_cache=False
    )
    if not subscribed:
        # A callback query may only be answered once.
        await callback.answer(SUBSCRIPTION_FAIL, show_alert=True)
        return

    await callback.answer()
    user_repo = UserRepository(session)
    await user_repo.get_or_create(
        callback.from_user.id,
        username=callback.from_user.username,
        first_name=callback.from_user.first_name,
    )
    await user_repo.set_subscribed(callback.from_user.id, True)
    await session.commit()

    chat_id = callback.message.chat.id if callback.message else callback.from_user.id
    try:
        if callback.message:
            await callback.message.edit_text(SUBSCRIPTION_OK, parse_mode="HTML")
    except Exception as exc:  # Old or inaccessible message: just send a new one.
        logger.debug("subscription_message_edit_failed", error=str(exc))
    await callback.bot.send_message(
        chat_id,
        "Отправь ссылку на плейлист 👇",
        reply_markup=main_menu_keyboard(),
    )
