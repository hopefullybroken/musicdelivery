from aiogram import Router
from aiogram.filters import Command
from aiogram.types import Message

from playlist_bot.admin.stats import format_admin_stats
from playlist_bot.config import get_settings
from playlist_bot.db.repository import AdminStatsRepository
from sqlalchemy.ext.asyncio import AsyncSession

router = Router()


@router.message(Command("admin"))
async def cmd_admin(message: Message, session: AsyncSession) -> None:
    settings = get_settings()
    if message.from_user.id not in settings.admin_ids:
        return

    repo = AdminStatsRepository(session)
    stats = await repo.get_stats()
    await message.answer(format_admin_stats(stats), parse_mode="HTML")
