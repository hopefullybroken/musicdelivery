"""Inline query handler — @<bot username> song name → instant results with MP3 download in any chat."""
from aiogram import Router
from aiogram.exceptions import TelegramForbiddenError
from aiogram.types import (
    ChosenInlineResult,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    InlineQuery,
    InlineQueryResultArticle,
    InputTextMessageContent,
)

from playlist_bot.bot.audio import download_and_send_audio, search_songs
from playlist_bot.logging_setup import get_logger
from playlist_bot.processing.progress import escape_html

router = Router()
logger = get_logger(__name__)

# Telegram drops inline answers that arrive too late ("query is too old").
_INLINE_SEARCH_TIMEOUT_SECONDS = 8.0


@router.inline_query()
async def handle_inline_query(query: InlineQuery, **kwargs) -> None:
    search_text = (query.query or "").strip()
    if len(search_text) < 2:
        await query.answer(results=[], cache_time=1)
        return

    items = await search_songs(search_text[:200], timeout=_INLINE_SEARCH_TIMEOUT_SECONDS)

    results = []
    number_emojis = ["1️⃣", "2️⃣", "3️⃣", "4️⃣", "5️⃣"]
    for i, item in enumerate(items[:5]):
        emoji = number_emojis[i]
        video_id = item["video_id"]
        title_display = (item.get("title") or "Unknown")[:80]
        channel = (item.get("channel") or "")[:40]

        # Inline button attached to the query result message
        dl_keyboard = InlineKeyboardMarkup(
            inline_keyboard=[
                [
                    InlineKeyboardButton(
                        text="⬇️ Скачать MP3 🎵",
                        callback_data=f"dl_song:{video_id}",
                    )
                ]
            ]
        )

        results.append(
            InlineQueryResultArticle(
                id=f"{video_id}_{i}",
                title=f"{emoji} {title_display}",
                description=f"🎤 {channel}",
                reply_markup=dl_keyboard,
                input_message_content=InputTextMessageContent(
                    message_text=(
                        f"🎵 <b>{escape_html(title_display)}</b>\n"
                        f"🎤 <i>{escape_html(channel)}</i>\n\n"
                        f"👇 <i>Нажми кнопку ниже, чтобы скачать MP3:</i>"
                    ),
                    parse_mode="HTML",
                ),
            )
        )

    # Empty results are cached only briefly so a timed-out search can be retried.
    await query.answer(results=results, cache_time=5 if results else 1, is_personal=True)
    logger.info("inline_query_answered", query=search_text, count=len(results))


@router.chosen_inline_result()
async def handle_chosen_inline_result(chosen: ChosenInlineResult, **kwargs) -> None:
    """Triggered when user clicks an inline query result: auto-sends the MP3 audio file."""
    video_id = chosen.result_id.rsplit("_", 1)[0]
    url = f"https://www.youtube.com/watch?v={video_id}"
    user_id = chosen.from_user.id

    logger.info("chosen_inline_result_auto_download", video_id=video_id, user_id=user_id)

    try:
        status_msg = await chosen.bot.send_message(
            user_id, "⬇️ Отправляю аудиофайл для выбранного трека…"
        )
    except TelegramForbiddenError:
        # The user never started a private chat with the bot.
        logger.info("chosen_inline_result_user_unreachable", user_id=user_id)
        return

    if await download_and_send_audio(chosen.bot, user_id, url):
        try:
            await status_msg.delete()
        except Exception:
            pass
    else:
        await status_msg.edit_text("❌ Не удалось скачать аудиозапись.")
