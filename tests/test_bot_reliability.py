"""Tests for fixes that keep the bot answering."""
import asyncio
import uuid
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from aiogram.enums import ChatMemberStatus
from aiogram.exceptions import TelegramBadRequest, TelegramNetworkError
from aiogram.methods import GetChatMember
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from playlist_bot.bot import subscription
from playlist_bot.bot.handlers.errors import GENERIC_ERROR_TEXT, on_error
from playlist_bot.config import Settings
from playlist_bot.db import session as db_session
from playlist_bot.db.models import Base, Playlist, PlaylistStatus, User
from playlist_bot.processing import queue
from playlist_bot.processing.progress import (
    build_export_messages,
    format_analysis_message,
    format_processing_message,
)
from playlist_bot.processing.ytdlp_utils import build_audio_send_kwargs, collect_files


def _settings(**overrides) -> Settings:
    return Settings(bot_token="test-token", **overrides)


# ---------------------------------------------------------------------------
# Database engine reuse
# ---------------------------------------------------------------------------


def test_engine_is_shared_within_a_loop_and_disposed(monkeypatch, tmp_path):
    monkeypatch.setattr(
        db_session,
        "get_settings",
        lambda: _settings(database_url=f"sqlite+aiosqlite:///{tmp_path / 'db.sqlite'}"),
    )

    async def scenario():
        first = db_session.get_engine()
        assert db_session.get_engine() is first
        assert db_session.get_session_factory() is db_session.get_session_factory()
        # Background processing has its own pool so it cannot starve handlers.
        assert db_session.get_engine(db_session.PROCESSING) is not first
        await db_session.dispose_engine()
        assert db_session.get_engine() is not first
        await db_session.dispose_engine()
        return first

    engine_a = asyncio.run(scenario())
    engine_b = asyncio.run(scenario())
    # A new event loop (e.g. the next Celery task) never reuses an old engine.
    assert engine_a is not engine_b
    assert not db_session._ENGINES


# ---------------------------------------------------------------------------
# HTML escaping
# ---------------------------------------------------------------------------


def test_messages_escape_html_in_titles_and_names():
    progress = format_processing_message(
        "R&B <3", 1, 2, 1, 0, current_track="Simon & Garfunkel — <Intro>"
    )
    assert "R&amp;B &lt;3" in progress
    assert "Simon &amp; Garfunkel — &lt;Intro&gt;" in progress
    assert "<b>" in progress  # our own markup stays intact

    analysis = format_analysis_message("Rock & Roll", 3, "A <B>")
    assert "Rock &amp; Roll" in analysis and "A &lt;B&gt;" in analysis

    track = SimpleNamespace(
        position=1,
        artist="A&B",
        title="x",
        match_status="found",
        match_url='https://youtube.com/watch?v=1&t="2"',
        match_source="youtube",
    )
    export = build_export_messages("Mix <1>", [track])[0]
    assert "Mix &lt;1&gt;" in export
    assert 'href="https://youtube.com/watch?v=1&amp;t=&quot;2&quot;"' in export


# ---------------------------------------------------------------------------
# Audio files
# ---------------------------------------------------------------------------


def test_collect_files_ignores_partial_downloads(tmp_path):
    (tmp_path / "Song.m4a.part").write_bytes(b"partial")
    (tmp_path / "Song.webp").write_bytes(b"img")
    (tmp_path / "Song.m4a").write_bytes(b"audio")

    audio, thumb = collect_files(str(tmp_path))

    assert audio == str(tmp_path / "Song.m4a")
    assert thumb == str(tmp_path / "Song.webp")


def test_audio_send_kwargs_keep_real_extension(tmp_path):
    audio = tmp_path / "x.m4a"
    audio.write_bytes(b"a")
    jpg = tmp_path / "cover.jpg"
    jpg.write_bytes(b"j")
    webp = tmp_path / "cover.webp"
    webp.write_bytes(b"w")

    kwargs = build_audio_send_kwargs(1, str(audio), "Song/Name", "AC/DC", str(jpg))
    assert kwargs["audio"].filename == "AC_DC - Song_Name.m4a"
    assert "thumbnail" in kwargs

    kwargs = build_audio_send_kwargs(1, str(audio), "Song", "Artist", str(webp))
    assert "thumbnail" not in kwargs  # Telegram only accepts JPEG covers


# ---------------------------------------------------------------------------
# Subscription gate
# ---------------------------------------------------------------------------


@pytest.fixture
def gate(monkeypatch):
    monkeypatch.setattr(subscription, "get_settings", lambda: _settings(channel_id="@channel"))
    subscription._subscribed_until.clear()
    yield
    subscription._subscribed_until.clear()


@pytest.mark.asyncio
async def test_subscription_gate_disabled_without_channel(monkeypatch):
    monkeypatch.setattr(subscription, "get_settings", lambda: _settings(channel_id=""))
    bot = AsyncMock()
    assert await subscription.check_channel_subscription(bot, 1) is True
    bot.get_chat_member.assert_not_called()


@pytest.mark.asyncio
async def test_subscription_positive_answer_is_cached(gate):
    bot = AsyncMock()
    bot.get_chat_member.return_value = SimpleNamespace(status=ChatMemberStatus.MEMBER)

    assert await subscription.check_channel_subscription(bot, 1) is True
    assert await subscription.check_channel_subscription(bot, 1) is True
    assert bot.get_chat_member.await_count == 1


@pytest.mark.asyncio
async def test_subscription_left_user_is_rejected_and_not_cached(gate):
    bot = AsyncMock()
    bot.get_chat_member.return_value = SimpleNamespace(status=ChatMemberStatus.LEFT)

    assert await subscription.check_channel_subscription(bot, 1) is False
    assert await subscription.check_channel_subscription(bot, 1) is False
    assert bot.get_chat_member.await_count == 2


@pytest.mark.asyncio
async def test_subscription_network_error_does_not_lock_users_out(gate):
    bot = AsyncMock()
    bot.get_chat_member.side_effect = TelegramNetworkError(
        method=GetChatMember(chat_id="@channel", user_id=1), message="timeout"
    )
    assert await subscription.check_channel_subscription(bot, 1) is True


@pytest.mark.asyncio
async def test_subscription_misconfigured_channel_is_rejected(gate):
    bot = AsyncMock()
    bot.get_chat_member.side_effect = TelegramBadRequest(
        method=GetChatMember(chat_id="@channel", user_id=1), message="chat not found"
    )
    assert await subscription.check_channel_subscription(bot, 1) is False


# ---------------------------------------------------------------------------
# Error handler
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_error_handler_replies_to_the_user():
    message = AsyncMock()
    update = SimpleNamespace(
        update_id=1, event_type="message", message=message, callback_query=None
    )

    handled = await on_error(SimpleNamespace(exception=RuntimeError("boom"), update=update))

    assert handled is True
    message.answer.assert_awaited_once_with(GENERIC_ERROR_TEXT)


@pytest.mark.asyncio
async def test_error_handler_ignores_unmodified_message_errors():
    message = AsyncMock()
    update = SimpleNamespace(
        update_id=1, event_type="callback_query", message=None, callback_query=message
    )
    exc = TelegramBadRequest(
        method=GetChatMember(chat_id=1, user_id=1),
        message="Bad Request: message is not modified",
    )

    assert await on_error(SimpleNamespace(exception=exc, update=update)) is True
    message.answer.assert_not_called()


# ---------------------------------------------------------------------------
# Queue: recovery after restarts and broker failures
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_interrupted_playlists_are_resumed_or_expired(monkeypatch, tmp_path):
    engine = create_async_engine(f"sqlite+aiosqlite:///{tmp_path / 'q.sqlite'}")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    now = datetime.now(UTC)

    fresh_id, old_id, done_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    async with factory() as session:
        session.add(User(id=7))
        for pid, status, age in (
            (fresh_id, PlaylistStatus.PROCESSING, timedelta(minutes=5)),
            (old_id, PlaylistStatus.PENDING, timedelta(days=3)),
            (done_id, PlaylistStatus.COMPLETED, timedelta(minutes=1)),
        ):
            session.add(
                Playlist(
                    id=pid, user_id=7, source_service="spotify", source_playlist_id="x",
                    source_url="u", status=status, created_at=now - age,
                )
            )
        await session.commit()

    enqueued = []
    monkeypatch.setattr(queue, "get_session_factory", lambda: factory)
    monkeypatch.setattr(
        queue, "enqueue_playlist", lambda pid, user_id=None: enqueued.append((pid, user_id))
    )

    assert await queue.recover_interrupted_playlists(now=now) == 1
    assert enqueued == [(str(fresh_id), 7)]
    async with factory() as session:
        assert (await session.get(Playlist, old_id)).status == PlaylistStatus.FAILED
        assert (await session.get(Playlist, done_id)).status == PlaylistStatus.COMPLETED
    await engine.dispose()


def test_celery_enqueue_failure_falls_back_to_inline(monkeypatch):
    from playlist_bot.processing import tasks

    monkeypatch.setattr(queue, "get_settings", lambda: _settings(use_inline_worker=False))

    def broken_delay(*args, **kwargs):
        raise ConnectionError("redis is down")

    monkeypatch.setattr(tasks.process_playlist_task, "delay", broken_delay)
    started = []
    monkeypatch.setattr(queue, "_start_inline", lambda pid, user_id: started.append((pid, user_id)))

    playlist_id = uuid.uuid4()
    queue.enqueue_playlist(str(playlist_id), user_id=5)

    assert started == [(playlist_id, 5)]


# ---------------------------------------------------------------------------
# Help text and menu follow the bot's own settings
# ---------------------------------------------------------------------------


def test_help_message_uses_the_real_bot_username():
    from playlist_bot.bot.messages import build_help_message

    text = build_help_message("auicdeliferybot", channel_enabled=False)

    assert "@auicdeliferybot название" in text
    assert "takemusicbot" not in text
    assert "Подпишись на наш канал" not in text
    assert text.count("1. ") == 1


def test_help_message_mentions_the_channel_only_when_set():
    from playlist_bot.bot.messages import build_help_message

    text = build_help_message(None, channel_enabled=True)

    assert "1. Подпишись на наш канал" in text
    assert "@имя_бота" in text


def test_channel_button_is_hidden_without_a_channel(monkeypatch):
    from playlist_bot.bot import keyboards

    def labels(channel_id):
        monkeypatch.setattr(keyboards, "get_settings", lambda: _settings(channel_id=channel_id))
        rows = keyboards.main_menu_keyboard().keyboard
        return [button.text for row in rows for button in row]

    assert "📢 Наш канал" not in labels("")
    assert "📢 Наш канал" in labels("@somechannel")
