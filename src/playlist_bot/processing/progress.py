from html import escape


def escape_html(text: object) -> str:
    """Escape user/provider text for Telegram HTML messages."""
    return escape(str(text or ""), quote=False)


def render_progress_bar(current: int, total: int, width: int = 10) -> str:
    if total <= 0:
        return "░" * width
    filled = int(width * current / total)
    return "█" * filled + "░" * (width - filled)


def format_processing_message(
    title: str,
    current: int,
    total: int,
    found: int,
    not_found: int,
    errors: int = 0,
    current_track: str | None = None,
) -> str:
    pct = int(current / total * 100) if total else 0
    bar = render_progress_bar(current, total)
    lines = [
        "🎵 <b>Обработка плейлиста</b>",
        f"<b>{escape_html(title)}</b>",
        "",
        f"{bar} {pct}%",
        f"{current} / {total}",
        "",
        f"☑ Найдено: {found}",
        f"⚠️ Не найдено: {not_found}",
    ]
    if errors:
        lines.append(f"❌ Ошибки: {errors}")
    if current_track:
        lines.append(f"\n🎵 Сейчас: <i>{escape_html(current_track)}</i>")
    return "\n".join(lines)


def format_queued_message(title: str, total: int, ahead: int) -> str:
    """Format the waiting state before a user's playlist starts processing."""
    return "\n".join(
        [
            "🕐 <b>Плейлист в очереди</b>",
            f"<b>{escape_html(title)}</b>",
            "",
            f"Треков: {total}",
            f"Перед тобой в очереди: {ahead}",
            "",
            "Обработка начнётся автоматически.",
        ]
    )


def format_completed_message(
    title: str,
    total: int,
    found: int,
    not_found: int,
    errors: int = 0,
    delivery_sent: int = 0,
    delivery_failed: int = 0,
) -> str:
    lines = [
        "🎉 <b>Обработка завершена</b>",
        f"<b>{escape_html(title)}</b>",
        "",
        f"Обработано: {total} треков",
        f"✅ Найдены совпадения: {found}",
        f"⚠️ Не найдено: {not_found}",
        f"🎧 Отправлено аудио: {delivery_sent} / {found}",
    ]
    if errors:
        lines.append(f"❌ Ошибки: {errors}")
    if delivery_failed:
        lines.append(f"⚠️ Не удалось отправить аудио: {delivery_failed}")
    return "\n".join(lines)


def format_analysis_message(title: str, track_count: int, author: str = "") -> str:
    lines = [
        "🔍 <b>Анализирую плейлист…</b>",
        "",
        f"📋 Название: <b>{escape_html(title)}</b>",
    ]
    if author:
        lines.append(f"👤 Автор: {escape_html(author)}")
    lines.extend(
        [
            f"🎵 Треков найдено: <b>{track_count}</b>",
            "",
            "⏳ Подготовка к обработке…",
        ]
    )
    return "\n".join(lines)


def build_export_text(playlist_title: str, tracks: list) -> str:
    lines = [f"Playlist: {playlist_title}", "=" * 50, ""]
    for track in tracks:
        status_icon = "✓" if track.match_status.value == "found" else "✗"
        line = f"{track.position:04d}. [{status_icon}] {track.artist} - {track.title}"
        if track.match_url:
            line += f"\n     → {track.match_url}"
        lines.append(line)
    return "\n".join(lines)


def build_export_messages(playlist_title: str, tracks: list, max_chars: int = 3800) -> list[str]:
    """Format matching results as a list of Telegram HTML message chunks."""
    header = f"📄 <b>Список треков — {escape_html(playlist_title)}</b>\n\n"
    chunks: list[str] = []
    current_lines: list[str] = [header]
    current_length = len(header)

    for track in tracks:
        status = track.match_status.value if hasattr(track.match_status, "value") else str(track.match_status)
        if status == "found":
            icon = "✅"
        elif status == "error":
            icon = "❌"
        else:
            icon = "⚠️"

        safe_artist = escape_html(track.artist)
        safe_title = escape_html(track.title)

        line = f"<b>{track.position}.</b> {icon} <b>{safe_artist}</b> — {safe_title}"
        if track.match_url:
            source = (getattr(track, "match_source", None) or "").lower()
            if source == "soundcloud":
                source_label = "SoundCloud"
            elif source == "youtube":
                source_label = "YouTube"
            elif source:
                source_label = source.capitalize()
            else:
                source_label = "YouTube"
            line += f' (<a href="{escape(track.match_url, quote=True)}">{source_label}</a>)'

        line_len = len(line) + 1
        if current_length + line_len > max_chars and len(current_lines) > 1:
            chunks.append("\n".join(current_lines))
            chunk_header = f"📄 <b>Список треков — {escape_html(playlist_title)} (продолжение)</b>\n\n"
            current_lines = [chunk_header, line]
            current_length = len(chunk_header) + line_len
        else:
            current_lines.append(line)
            current_length += line_len

    if current_lines:
        chunks.append("\n".join(current_lines))

    return chunks


def format_rate_limit_warning() -> str:
    return (
        "⏳ <b>YouTube замедляет запросы.</b>\n"
        "Обработка продолжается, но может занять чуть больше времени."
    )
