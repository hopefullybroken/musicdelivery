class SpotifyError(Exception):
    """Base Spotify provider error."""

    def user_message(self) -> str:
        return "❌ Не удалось получить данные из Spotify. Попробуй ещё раз чуть позже."


class SpotifyAccessError(SpotifyError):
    """Playlist inaccessible — private playlist, or Spotify refused the request."""

    def user_message(self) -> str:
        return (
            "❌ Spotify не дал доступ к плейлисту.\n\n"
            "Возможные причины:\n"
            "• Плейлист <b>приватный</b> — сделай его публичным в Spotify\n"
            "• Spotify временно ограничил запросы — попробуй ещё раз через пару минут"
        )


class SpotifyNotFoundError(SpotifyError):
    """Playlist not found (404)."""

    def user_message(self) -> str:
        return "❌ Плейлист не найден. Проверь ссылку."
