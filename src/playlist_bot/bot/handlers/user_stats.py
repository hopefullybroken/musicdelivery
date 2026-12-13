"""User personal statistics handler — /mystats."""

from aiogram import Router
from aiogram.filters import Command
from aiogram.types import Message
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from playlist_bot.db.models import Playlist, PlaylistStatus, User
from playlist_bot.db.repository import UserRepository

router = Router()


@router.message(Command("mystats"))
@router.message(lambda m: m.text in ("📊 Моя статистика", "Статистика"))
async def cmd_my_stats(message: Message, session: AsyncSession) -> None:
    user_id = message.from_user.id
    user_repo = UserRepository(session)
    user = await user_repo.get_or_create(user_id)

    # Calculate aggregate stats from playlists
    result = await session.execute(
        select(
            func.count(Playlist.id),
            func.coalesce(func.sum(Playlist.found_count), 0),
            func.coalesce(func.sum(Playlist.not_found_count), 0),
        ).where(
            Playlist.user_id == user_id,
            Playlist.status == PlaylistStatus.COMPLETED,
        )
    )
    completed_count, found_tracks, not_found_tracks = result.one()

    member_since = user.first_seen_at.strftime("%d.%m.%Y") if user.first_seen_at else "Неизвестно"
    sub_status = "✅ Активна" if user.is_subscribed else "❌ Не подписан"

    lines = [
        "📊 <b>Твоя статистика</b>\n",
        f"👤 Пользователь: <b>{message.from_user.full_name}</b>",
        f"📅 С нами с: <b>{member_since}</b>",
        f"📢 Подписка на канал: <b>{sub_status}</b>\n",
        f"🎵 Обработано плейлистов: <b>{completed_count}</b>",
        f"✅ Найдено треков: <b>{found_tracks}</b>",
        f"⚠️ Не найдено: <b>{not_found_tracks}</b>",
    ]

    total_attempted = found_tracks + not_found_tracks
    if total_attempted > 0:
        success_rate = round(found_tracks / total_attempted * 100, 1)
        lines.append(f"🎯 Успешность поиска: <b>{success_rate}%</b>")

    await message.answer("\n".join(lines), parse_mode="HTML")
