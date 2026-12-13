START_MESSAGE = (
    "🎧 <b>Перенеси свой плейлист в Telegram</b>\n\n"
    "Просто отправь ссылку на плейлист, и я автоматически обработаю все треки.\n\n"
    "<b>Поддерживаемые сервисы:</b>\n"
    "• 💚 Spotify\n"
    "• 🟡 Yandex Music\n"
    "• 🟠 SoundCloud\n\n"
    "🔍 Или просто напиши название песни, и я пришлю её в MP3."
)

_HELP_LINKS = (
    "<b>Поддерживаемые ссылки:</b>\n"
    "• 💚 Spotify: <code>open.spotify.com/playlist/...</code>, <code>album/...</code>, <code>artist/...</code>, <code>track/...</code> или <code>spotify.link/...</code>\n"
    "• 🟡 Yandex Music: <code>music.yandex.ru/users/.../playlists/...</code>, <code>playlists/...</code>, <code>album/...</code>, <code>artist/...</code> или <code>track/...</code>\n"
    "• 🟠 SoundCloud: <code>soundcloud.com/.../sets/...</code>, ссылка на трек или <code>on.soundcloud.com/...</code>\n\n"
)


def build_help_message(bot_username: str | None, channel_enabled: bool) -> str:
    """Help text that only mentions what this bot instance actually has."""
    steps = []
    if channel_enabled:
        steps.append("Подпишись на наш канал (если ещё не подписан)")
    steps += [
        "Отправь ссылку на плейлист",
        "Дождись обработки — бот покажет прогресс",
        "Получи треки и списки прямо в чат!",
    ]
    numbered = "\n".join(f"{number}. {step}" for number, step in enumerate(steps, start=1))
    mention = f"@{bot_username}" if bot_username else "@имя_бота"
    return (
        "ℹ️ <b>Помощь</b>\n\n"
        f"{numbered}\n\n"
        f"{_HELP_LINKS}"
        "🔍 <b>Поиск отдельной песни:</b>\n"
        "Просто напиши название песни в чат или используй инлайн-режим в любом чате: "
        f"<code>{mention} название</code>"
    )


SUBSCRIPTION_REQUIRED = (
    "🔒 <b>Чтобы начать обработку плейлиста, подпишись на наш канал.</b>\n\n"
    "Там публикуются обновления проекта, музыкальные инструменты и полезные функции."
)

SUBSCRIPTION_OK = "✅ Подписка подтверждена! Теперь отправь ссылку на плейлист."

SUBSCRIPTION_FAIL = (
    "❌ Подписка не найдена.\n\n"
    "Подпишись на канал и нажми «Я подписался»."
)

UNSUPPORTED_LINK = (
    "⚠️ Не удалось распознать ссылку.\n\n"
    "<b>Поддерживаемые ссылки:</b>\n"
    "• 💚 Spotify: <code>open.spotify.com/playlist/...</code>, <code>album/...</code>, <code>artist/...</code> или <code>spotify.link/...</code>\n"
    "• 🟡 Yandex Music: <code>music.yandex.ru/playlists/...</code>, <code>users/.../playlists/...</code>, <code>album/...</code> или <code>artist/...</code>\n"
    "• 🟠 SoundCloud: <code>soundcloud.com/.../sets/...</code> или короткие ссылки <code>on.soundcloud.com/...</code>"
)



PROCESSING_STARTED = "⏳ Обработка запущена! Следи за прогрессом ниже."

PLAYLIST_HISTORY_EMPTY = "📚 У тебя пока нет обработанных плейлистов."

RATE_LIMIT_WARNING = (
    "⏳ <b>YouTube временно замедляет запросы.</b>\n"
    "Обработка продолжается, треки будут скачаны чуть позже."
)
