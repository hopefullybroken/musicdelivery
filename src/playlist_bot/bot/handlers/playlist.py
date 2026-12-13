import asyncio
import re
import uuid

from aiogram import F, Router
from aiogram.types import CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, Message
from sqlalchemy.ext.asyncio import AsyncSession

from playlist_bot.bot.keyboards import cancel_playlist_keyboard, subscription_keyboard
from playlist_bot.bot.messages import (
    PLAYLIST_HISTORY_EMPTY,
    PROCESSING_STARTED,
    SUBSCRIPTION_REQUIRED,
    UNSUPPORTED_LINK,
)
from playlist_bot.bot.subscription import check_channel_subscription
from playlist_bot.config import get_settings
from playlist_bot.db.models import PlaylistStatus, Track
from playlist_bot.db.repository import PlaylistRepository, UserRepository
from playlist_bot.logging_setup import get_logger
from playlist_bot.processing.progress import (
    build_export_messages,
    escape_html,
    format_analysis_message,
    format_processing_message,
    format_queued_message,
)
from playlist_bot.processing.queue import enqueue_playlist
from playlist_bot.providers import get_provider, resolve_playlist_link
from playlist_bot.providers.base import PlaylistInfo
from playlist_bot.providers.registry import DetectedLink
from playlist_bot.providers.spotify.errors import SpotifyError

router = Router()
logger = get_logger(__name__)

URL_PATTERN = re.compile(r"https?://\S+")
MAX_ACTIVE_PLAYLISTS_PER_USER = 3

SERVICE_NAMES = {
    "spotify": "плейлист из Spotify",
    "yandex_music": "плейлист из Yandex Music",
    "soundcloud": "плейлист из SoundCloud",
}


@router.message(
    F.text.in_([
        "📚 Мои плейлисты",
        "Мои плейлисты",
        "🎵 Мой плейлист",
        "Мой плейлист",
        "мой плейлист",
        "мой плэйлист",
    ])
)
async def my_playlists(message: Message, session: AsyncSession) -> None:
    repo = PlaylistRepository(session)
    playlists = await repo.list_by_user(message.from_user.id, limit=10)
    if not playlists:
        await message.answer(PLAYLIST_HISTORY_EMPTY)
        return

    lines = ["📚 <b>Мои плейлисты</b>\n"]
    status_icons = {
        PlaylistStatus.COMPLETED: "✅",
        PlaylistStatus.PROCESSING: "⏳",
        PlaylistStatus.PENDING: "🕐",
        PlaylistStatus.FAILED: "❌",
        PlaylistStatus.CANCELLED: "🚫",
    }
    buttons = []
    for p in playlists:
        icon = status_icons.get(p.status, "•")
        lines.append(
            f"{icon} <b>{escape_html(p.title)}</b> — {p.track_count} треков "
            f"(✓{p.found_count} / ✗{p.not_found_count})"
        )
        if p.status == PlaylistStatus.COMPLETED:
            title_short = (p.title or "Плейлист")[:24]
            buttons.append([
                InlineKeyboardButton(text=f"📄 Треки: {title_short}", callback_data=f"result:{p.id}")
            ])

    reply_markup = InlineKeyboardMarkup(inline_keyboard=buttons) if buttons else None
    await message.answer("\n".join(lines), parse_mode="HTML", reply_markup=reply_markup)


@router.message(F.text.regexp(URL_PATTERN))
async def handle_playlist_url(message: Message, session: AsyncSession) -> None:
    url_match = URL_PATTERN.search(message.text or "")
    if not url_match:
        await message.answer(UNSUPPORTED_LINK, parse_mode="HTML")
        return
    url = url_match.group(0).rstrip(").,!?»\"'")

    subscribed = await check_channel_subscription(message.bot, message.from_user.id)
    if not subscribed:
        await message.answer(
            SUBSCRIPTION_REQUIRED,
            reply_markup=subscription_keyboard(),
            parse_mode="HTML",
        )
        return

    detected = await resolve_playlist_link(url)
    if detected is None:
        await message.answer(UNSUPPORTED_LINK, parse_mode="HTML")
        return

    user_repo = UserRepository(session)
    await user_repo.get_or_create(
        message.from_user.id,
        username=message.from_user.username,
        first_name=message.from_user.first_name,
    )
    await user_repo.set_subscribed(message.from_user.id, True)
    await session.commit()

    settings = get_settings()
    playlist_repo = PlaylistRepository(session)
    active_count = await playlist_repo.count_active_by_user(message.from_user.id)
    if active_count >= MAX_ACTIVE_PLAYLISTS_PER_USER:
        await message.answer(
            "⚠️ У тебя уже обрабатывается несколько плейлистов. "
            "Пожалуйста, дождись завершения текущих задач!",
            parse_mode="HTML",
        )
        return

    global_active = await playlist_repo.count_global_active()
    if global_active >= settings.max_global_queue:
        await message.answer(
            "⏳ <b>Сервер сейчас перегружен.</b>\n\n"
            "Слишком много плейлистов обрабатывается одновременно. "
            "Пожалуйста, попробуй снова через несколько минут! 🙏",
            parse_mode="HTML",
        )
        return

    # Reading a big playlist can take a while: answer right away so the user
    # knows the link was received.
    status_msg = await message.answer(
        f"🔍 Получаю {SERVICE_NAMES.get(detected.service, 'плейлист')}…"
    )
    info, error_text = await _fetch_playlist_info(detected, settings.playlist_fetch_timeout)
    if info is None:
        await _replace_status(status_msg, message, error_text)
        return

    if not info.tracks:
        await _replace_status(
            status_msg, message, "⚠️ В плейлисте нет треков, которые можно обработать."
        )
        return

    notices: list[str] = []
    if info.notice:
        notices.append(info.notice)
    tracks = list(info.tracks)
    if len(tracks) > settings.max_playlist_tracks:
        notices.append(
            f"В плейлисте {len(tracks)} треков — обработаю первые "
            f"{settings.max_playlist_tracks}."
        )
        tracks = tracks[: settings.max_playlist_tracks]

    playlist = await playlist_repo.create(
        user_id=message.from_user.id,
        source_service=detected.service,
        source_playlist_id=detected.playlist_id,
        source_url=url,
        title=(info.title or "Плейлист")[:500],
        author=(info.author or "")[:255],
        track_count=len(tracks),
        chat_id=message.chat.id,
    )
    await playlist_repo.bulk_add_tracks(
        [
            Track(
                playlist_id=playlist.id,
                position=position,
                title=(t.title or "Unknown")[:500],
                artist=(t.artist or "Unknown Artist")[:500],
                album=t.album[:500] if t.album else None,
                source_track_id=(t.source_track_id or "")[:255],
            )
            # Positions are renumbered so they stay unique and gap-free.
            for position, t in enumerate(tracks, 1)
        ]
    )
    await session.commit()

    queued_ahead = max(
        await playlist_repo.count_active_by_user(message.from_user.id) - 1,
        0,
    )

    await _replace_status(
        status_msg,
        message,
        format_analysis_message(info.title, len(tracks), info.author),
    )
    for notice in notices:
        await message.answer(f"ℹ️ {escape_html(notice)}", parse_mode="HTML")

    if queued_ahead:
        progress_text = format_queued_message(info.title, len(tracks), queued_ahead)
    else:
        progress_text = format_processing_message(info.title, 0, len(tracks), 0, 0)
    progress_msg = await message.answer(
        progress_text,
        parse_mode="HTML",
        reply_markup=cancel_playlist_keyboard(str(playlist.id)),
    )

    await playlist_repo.set_progress_message(playlist.id, progress_msg.message_id)
    await session.commit()

    enqueue_playlist(str(playlist.id), user_id=message.from_user.id)
    if queued_ahead:
        await message.answer(
            f"🕐 Плейлист добавлен в очередь.\nПеред тобой: {queued_ahead}",
            parse_mode="HTML",
        )
    else:
        await message.answer(PROCESSING_STARTED)

    logger.info(
        "playlist_queued",
        playlist_id=str(playlist.id),
        user_id=message.from_user.id,
        service=detected.service,
        tracks=len(tracks),
    )


async def _fetch_playlist_info(
    detected: DetectedLink, timeout: float
) -> tuple[PlaylistInfo | None, str]:
    """Fetch the playlist; on failure return (None, message for the user)."""
    try:
        provider = get_provider(detected.service)
        info = await asyncio.wait_for(
            provider.fetch_playlist(detected.playlist_id), timeout=timeout
        )
        return info, ""
    except TimeoutError:
        logger.error(
            "playlist_fetch_timed_out",
            service=detected.service,
            playlist_id=detected.playlist_id,
            timeout=timeout,
        )
        return None, (
            "⌛ Сервис слишком долго не отвечает. Попробуй отправить ссылку ещё раз чуть позже."
        )
    except SpotifyError as exc:
        logger.warning("playlist_fetch_failed", service=detected.service, error=str(exc))
        return None, exc.user_message()
    except ValueError as exc:
        logger.warning("playlist_fetch_failed", service=detected.service, error=str(exc))
        return None, f"⚠️ {escape_html(exc)}"
    except Exception as exc:
        logger.error(
            "playlist_fetch_failed",
            service=detected.service,
            playlist_id=detected.playlist_id,
            error=f"{type(exc).__name__}: {exc}",
        )
        return None, "❌ Не удалось получить плейлист. Проверь ссылку и попробуй снова."


async def _replace_status(status_msg: Message, message: Message, text: str) -> None:
    try:
        await status_msg.edit_text(text, parse_mode="HTML")
    except Exception:
        await message.answer(text, parse_mode="HTML")


@router.callback_query(F.data.startswith("cancel_playlist:"))
async def cancel_playlist(callback: CallbackQuery, session: AsyncSession) -> None:
    playlist_id_str = callback.data.split(":", 1)[1]
    try:
        playlist_id = uuid.UUID(playlist_id_str)
    except ValueError:
        await callback.answer("Неверный идентификатор плейлиста.")
        return

    repo = PlaylistRepository(session)
    playlist = await repo.get(playlist_id)

    if playlist is None:
        await callback.answer("Плейлист не найден.")
        return

    if playlist.user_id != callback.from_user.id:
        await callback.answer("Это не твой плейлист.")
        return

    if playlist.status not in (PlaylistStatus.PENDING, PlaylistStatus.PROCESSING):
        await callback.answer("Обработка уже завершена.")
        return

    await repo.update_status(playlist_id, PlaylistStatus.CANCELLED)
    await session.commit()

    await callback.answer("🚫 Обработка отменена!")
    try:
        await callback.message.edit_text(
            f"🚫 <b>Обработка отменена</b>\n\n<b>{escape_html(playlist.title)}</b>",
            parse_mode="HTML",
        )
    except Exception:
        pass
    logger.info("playlist_cancelled", playlist_id=playlist_id_str, user_id=callback.from_user.id)


@router.callback_query(F.data.startswith("result:"))
async def handle_playlist_result(callback: CallbackQuery, session: AsyncSession) -> None:
    playlist_id_str = callback.data.split(":", 1)[1]
    try:
        playlist_id = uuid.UUID(playlist_id_str)
    except ValueError:
        await callback.answer("Неверный идентификатор плейлиста.")
        return

    repo = PlaylistRepository(session)
    playlist = await repo.get(playlist_id)

    if playlist is None:
        await callback.answer("Плейлист не найден.")
        return

    if playlist.user_id != callback.from_user.id:
        await callback.answer("Это не твой плейлист.")
        return

    await callback.answer("📄 Отправляю список треков…")
    tracks = sorted(playlist.tracks, key=lambda t: t.position)
    messages = build_export_messages(playlist.title, tracks)
    target_chat_id = callback.message.chat.id if callback.message else callback.from_user.id
    for msg in messages:
        await callback.bot.send_message(target_chat_id, msg, parse_mode="HTML")

