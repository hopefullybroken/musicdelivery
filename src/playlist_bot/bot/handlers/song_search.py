"""Song search handler — user sends a text query, bot shows 5 options, user taps to download."""
from aiogram import F, Router
from aiogram.exceptions import TelegramForbiddenError
from aiogram.types import (
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
)

from playlist_bot.bot.audio import download_and_send_audio, search_songs
from playlist_bot.bot.messages import UNSUPPORTED_LINK
from playlist_bot.logging_setup import get_logger
from playlist_bot.processing.progress import escape_html

router = Router()
logger = get_logger(__name__)

_MAX_QUERY_LENGTH = 200


def _song_choices_keyboard(items: list[dict]) -> InlineKeyboardMarkup:
    number_emojis = ["1️⃣", "2️⃣", "3️⃣", "4️⃣", "5️⃣"]
    buttons = []
    for i, item in enumerate(items[:5]):
        emoji = number_emojis[i]
        label = f"{emoji} {item['channel']} — {item['title']}"[:64]
        buttons.append(
            [InlineKeyboardButton(text=label, callback_data=f"dl_song:{item['video_id']}")]
        )
    return InlineKeyboardMarkup(inline_keyboard=buttons)


@router.message(F.text & ~F.text.startswith("/"))
async def handle_song_search(message: Message) -> None:
    """Triggered when user sends plain text that is not a URL or command."""
    query = (message.text or "").strip()
    if len(query) < 2:
        return
    query = query[:_MAX_QUERY_LENGTH]

    # If the user sent a link that wasn't recognized by the playlist handler,
    # don't search for the raw URL on YouTube — notify them with supported links.
    if "://" in query or any(
        d in query.lower() for d in ("spotify.com", "music.yandex", "soundcloud.com")
    ):
        await message.answer(UNSUPPORTED_LINK, parse_mode="HTML")
        return

    wait_msg = await message.answer("🔍 Ищу треки…")
    items = await search_songs(query)

    if not items:
        await wait_msg.edit_text("⚠️ Ничего не найдено. Попробуй уточнить запрос.")
        return

    await wait_msg.edit_text(
        f"🎵 <b>Результаты поиска:</b> <i>{escape_html(query)}</i>\n\nВыбери нужный трек:",
        reply_markup=_song_choices_keyboard(items),
        parse_mode="HTML",
    )


@router.callback_query(F.data.startswith("dl_song:"))
async def handle_song_download(callback: CallbackQuery) -> None:
    """Download and send the song the user selected (works from normal chat & inline messages)."""
    video_id = callback.data.split(":", 1)[1]
    url = f"https://www.youtube.com/watch?v={video_id}"

    # Inline messages have no chat of their own: send the file to the user's
    # private chat with the bot instead.
    target_chat_id = callback.message.chat.id if callback.message else callback.from_user.id
    try:
        status_msg = await callback.bot.send_message(target_chat_id, "⬇️ Скачиваю трек…")
    except TelegramForbiddenError:
        await callback.answer(
            "Сначала открой бота и нажми «Старт», чтобы он мог прислать тебе файл.",
            show_alert=True,
        )
        return
    await callback.answer("⏳ Скачиваю аудио…")

    sent = await download_and_send_audio(callback.bot, target_chat_id, url)
    if sent:
        try:
            await status_msg.delete()
        except Exception:
            pass
    else:
        await status_msg.edit_text("❌ Не удалось скачать трек. Попробуй другой вариант.")
