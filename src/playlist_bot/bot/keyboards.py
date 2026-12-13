from aiogram.types import (
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    KeyboardButton,
    ReplyKeyboardMarkup,
)

from playlist_bot.config import get_settings


def main_menu_keyboard() -> ReplyKeyboardMarkup:
    second_row = [KeyboardButton(text="ℹ️ Помощь")]
    # Without a configured channel the button would lead nowhere.
    if get_settings().channel_id.strip():
        second_row.append(KeyboardButton(text="📢 Наш канал"))
    return ReplyKeyboardMarkup(
        keyboard=[
            [
                KeyboardButton(text="📚 Мои плейлисты"),
                KeyboardButton(text="📊 Моя статистика"),
            ],
            second_row,
        ],
        resize_keyboard=True,
    )


def subscription_keyboard() -> InlineKeyboardMarkup:
    from playlist_bot.bot.subscription import channel_url as build_channel_url

    channel_url = build_channel_url(get_settings().channel_id)
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="📢 Подписаться", url=channel_url)],
            [InlineKeyboardButton(text="✅ Я подписался", callback_data="check_subscription")],
        ]
    )


def result_keyboard(playlist_id: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="📄 Получить результат", callback_data=f"result:{playlist_id}")],
        ]
    )


def cancel_playlist_keyboard(playlist_id: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="🚫 Отменить обработку", callback_data=f"cancel_playlist:{playlist_id}")],
        ]
    )


def playlist_item_keyboard(playlist_id: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="📄 Треки", callback_data=f"result:{playlist_id}")],
        ]
    )


playlist_result_keyboard = playlist_item_keyboard

