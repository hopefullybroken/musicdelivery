def format_admin_stats(stats: dict) -> str:
    return (
        "📊 <b>Admin Statistics</b>\n\n"
        f"👥 Пользователей: <b>{stats['total_users']}</b>\n"
        f"   +{stats['new_users_day']} за день\n"
        f"   +{stats['new_users_week']} за неделю\n"
        f"   +{stats['new_users_month']} за месяц\n\n"
        f"📋 Плейлистов: <b>{stats['total_playlists']}</b>\n"
        f"   ✅ Завершено: {stats['completed_playlists']}\n"
        f"   ❌ Ошибок: {stats['failed_playlists']}\n\n"
        f"🎵 Треков обработано: <b>{stats['total_tracks']}</b>\n"
        f"   Средний размер: {stats['avg_playlist_size']}\n"
        f"   ✓ Найдено: {stats['found_tracks']}\n"
        f"   ✗ Не найдено: {stats['not_found_tracks']}\n\n"
        f"📢 Подписчиков: {stats['subscribed_users']}\n"
        f"📈 Конверсия /start → подписка: {stats['conversion_start_to_sub']}%"
    )
