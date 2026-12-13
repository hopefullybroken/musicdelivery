from aiogram import F, Router
from aiogram.filters import Command, CommandStart
from aiogram.types import Message
from sqlalchemy.ext.asyncio import AsyncSession

from playlist_bot.bot.keyboards import main_menu_keyboard, subscription_keyboard
from playlist_bot.bot.messages import START_MESSAGE, SUBSCRIPTION_REQUIRED, build_help_message
from playlist_bot.bot.subscription import channel_url, check_channel_subscription
from playlist_bot.config import get_settings
from playlist_bot.db.repository import UserRepository

router = Router()


@router.message(CommandStart())
async def cmd_start(message: Message, session: AsyncSession) -> None:
    user_repo = UserRepository(session)
    await user_repo.get_or_create(
        message.from_user.id,
        username=message.from_user.username,
        first_name=message.from_user.first_name,
    )
    await session.commit()

    subscribed = await check_channel_subscription(message.bot, message.from_user.id)
    if subscribed:
        await user_repo.set_subscribed(message.from_user.id, True)
        await session.commit()
        await message.answer(START_MESSAGE, reply_markup=main_menu_keyboard(), parse_mode="HTML")
    else:
        await message.answer(
            SUBSCRIPTION_REQUIRED,
            reply_markup=subscription_keyboard(),
            parse_mode="HTML",
        )


@router.message(Command("help"))
@router.message(F.text == "ℹ️ Помощь")
async def cmd_help(message: Message) -> None:
    try:
        bot_username = (await message.bot.me()).username
    except Exception:  # noqa: BLE001 - Telegram unreachable: show the help without the name.
        bot_username = None
    channel_enabled = bool(get_settings().channel_id.strip())
    await message.answer(
        build_help_message(bot_username, channel_enabled),
        reply_markup=main_menu_keyboard(),
        parse_mode="HTML",
    )


@router.message(F.text == "📢 Наш канал")
async def cmd_channel(message: Message) -> None:
    channel = get_settings().channel_id.strip()
    if not channel:
        await message.answer("📢 Канал пока не указан.")
        return
    await message.answer(f"📢 Наш канал: {channel_url(channel)}")
