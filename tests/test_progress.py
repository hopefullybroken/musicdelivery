from playlist_bot.processing.progress import (
    format_processing_message,
    format_rate_limit_warning,
    render_progress_bar,
)


def test_render_progress_bar():
    assert render_progress_bar(5, 10, width=10) == "█████░░░░░"
    assert render_progress_bar(0, 10, width=10) == "░░░░░░░░░░"
    assert render_progress_bar(10, 10, width=10) == "██████████"


def test_format_processing_message_with_current_track():
    msg = format_processing_message(
        title="My Summer Vibes",
        current=3,
        total=10,
        found=2,
        not_found=1,
        errors=0,
        current_track="Daft Punk — Get Lucky",
    )
    assert "My Summer Vibes" in msg
    assert "30%" in msg
    assert "Daft Punk — Get Lucky" in msg
    assert "Сейчас:" in msg


def test_format_rate_limit_warning():
    warning = format_rate_limit_warning()
    assert "YouTube" in warning
    assert "замедляет" in warning
