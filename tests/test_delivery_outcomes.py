import asyncio
import time
import uuid
from unittest.mock import MagicMock

import pytest

from playlist_bot.db.models import Track, TrackDeliveryStatus, TrackMatchStatus
from playlist_bot.processing import runner, ytdlp_utils
from playlist_bot.processing.progress import format_completed_message
from playlist_bot.processing.runner import (
    AudioDeliveryOutcome,
    TrackWorkItem,
    _await_download_tasks,
    _snapshot_track,
)


@pytest.mark.asyncio
async def test_all_selected_matches_have_awaited_delivery_outcomes():
    track_ids = [uuid.uuid4() for _ in range(15)]
    gates = [asyncio.Event() for _ in track_ids]
    completed: set[int] = set()
    tasks = {}

    async def deliver(index: int) -> AudioDeliveryOutcome:
        await gates[index].wait()
        completed.add(index)
        return AudioDeliveryOutcome(
            track_ids[index],
            sent=index < 9,
            error=(
                None
                if index < 9
                else "download produced no audio file"
                if index == 9
                else "telegram rejected audio"
            ),
        )

    for index in range(len(track_ids)):
        task = asyncio.create_task(deliver(index))
        tasks[task] = track_ids[index]

    awaiting = asyncio.create_task(_await_download_tasks(tasks))
    await asyncio.sleep(0)
    assert not awaiting.done()

    for gate in gates:
        gate.set()

    outcomes = await awaiting
    assert len(outcomes) == 15
    assert completed == set(range(15))
    assert sum(outcome.sent for outcome in outcomes) == 9
    assert sum(not outcome.sent for outcome in outcomes) == 6


@pytest.mark.asyncio
async def test_unexpected_download_task_exception_becomes_failed_outcome():
    track_id = uuid.uuid4()

    async def fail():
        raise RuntimeError("download process crashed")

    task = asyncio.create_task(fail())
    outcomes = await _await_download_tasks({task: track_id})

    assert outcomes == [
        AudioDeliveryOutcome(track_id, sent=False, error="download process crashed")
    ]


@pytest.mark.asyncio
async def test_download_without_audio_file_is_reported_as_failure(monkeypatch, tmp_path):
    monkeypatch.setattr(
        runner,
        "download_audio",
        lambda *args, **kwargs: (None, str(tmp_path), "title", "artist", None),
    )
    monkeypatch.setattr(runner, "cleanup_temp", lambda _: None)

    sent, error = await runner._download_and_send_audio(
        MagicMock(),
        123,
        "artist",
        "title",
        "https://example.com/audio",
    )

    assert not sent
    assert error == "download produced no audio file"


def test_playlist_processing_uses_and_closes_a_bot_per_event_loop(monkeypatch):
    created_bots = []

    class FakeSession:
        def __init__(self):
            self.closed = False

        async def close(self):
            self.closed = True

    class FakeBot:
        def __init__(self, **kwargs):
            self.session = FakeSession()
            created_bots.append(self)

    calls = 0

    async def process_inner(playlist_id, settings, bot):
        nonlocal calls
        calls += 1
        if calls == 2:
            raise RuntimeError("processing failed")
        return {"playlist_id": str(playlist_id)}

    monkeypatch.setattr(runner, "Bot", FakeBot)
    monkeypatch.setattr(
        runner,
        "get_settings",
        lambda: type("SettingsStub", (), {"bot_token": "test-token"})(),
    )
    monkeypatch.setattr(runner, "_process_playlist", process_inner)

    playlist_id = uuid.uuid4()
    first_result = asyncio.run(runner.process_playlist(playlist_id))
    with pytest.raises(RuntimeError, match="processing failed"):
        asyncio.run(runner.process_playlist(playlist_id))

    assert first_result == {"playlist_id": str(playlist_id)}
    assert len(created_bots) == 2
    assert created_bots[0] is not created_bots[1]
    assert all(bot.session.closed for bot in created_bots)


@pytest.mark.asyncio
async def test_cancellation_is_not_recorded_as_a_delivery_failure():
    track_id = uuid.uuid4()

    async def cancel():
        raise asyncio.CancelledError

    task = asyncio.create_task(cancel())
    with pytest.raises(asyncio.CancelledError):
        await _await_download_tasks({task: track_id})


def test_track_snapshot_keeps_processing_fields_independent_of_orm_instance():
    track = Track(
        id=uuid.uuid4(),
        position=3,
        title="Title",
        artist="Artist",
        album="Album",
        source_track_id="source-id",
        match_status=TrackMatchStatus.PENDING,
        delivery_status=TrackDeliveryStatus.PENDING,
    )

    snapshot = _snapshot_track(track)
    track.artist = "Expired or changed ORM value"

    assert snapshot == TrackWorkItem(
        id=track.id,
        position=3,
        title="Title",
        artist="Artist",
        album="Album",
        source_track_id="source-id",
        match_status=TrackMatchStatus.PENDING,
        match_url=None,
        delivery_status=TrackDeliveryStatus.PENDING,
    )


@pytest.mark.asyncio
async def test_audio_download_timeout_fails_delivery_and_cleans_up_late_result(
    monkeypatch, tmp_path
):
    cleanup_done = asyncio.Event()
    cleaned_paths = []

    def slow_download(*args, **kwargs):
        time.sleep(0.05)
        return None, kwargs["temp_dir"], "Title", "Artist", None

    def record_cleanup(path):
        cleaned_paths.append(path)
        cleanup_done.set()

    monkeypatch.setattr(runner.tempfile, "mkdtemp", lambda: str(tmp_path))
    monkeypatch.setattr(runner, "_AUDIO_DOWNLOAD_TIMEOUT_SECONDS", 0.01)
    monkeypatch.setattr(runner, "download_audio", slow_download)
    monkeypatch.setattr(runner, "cleanup_temp", record_cleanup)

    result = await runner._download_and_send_audio(
        MagicMock(),
        123,
        "Artist",
        "Title",
        "https://example.com/audio",
    )

    assert result == (False, "audio download timed out")
    await asyncio.wait_for(cleanup_done.wait(), timeout=1)
    assert cleaned_paths == [str(tmp_path)]


def test_yt_dlp_retries_are_bounded(monkeypatch, tmp_path):
    monkeypatch.setattr(ytdlp_utils, "get_cookiefile", lambda: None)

    options = ytdlp_utils.build_ydl_opts(str(tmp_path))

    assert options["socket_timeout"] == 10
    assert options["retries"] == 2
    assert options["fragment_retries"] == 2
    assert options["extractor_retries"] == 2
    assert options["file_access_retries"] == 1


def test_completion_message_reports_delivery_separately_from_matches():
    message = format_completed_message(
        title="Test playlist",
        total=15,
        found=15,
        not_found=0,
        delivery_sent=9,
        delivery_failed=6,
    )

    assert "Найдены совпадения: 15" in message
    assert "Отправлено аудио: 9 / 15" in message
    assert "Не удалось отправить аудио: 6" in message
    assert "Успешно: 15" not in message


def test_download_semaphore_is_scoped_to_worker_event_loop():
    async def get_semaphore():
        return runner._get_download_semaphore()

    def from_new_loop():
        loop = asyncio.new_event_loop()
        try:
            return loop.run_until_complete(get_semaphore())
        finally:
            loop.close()

    first = from_new_loop()
    second = from_new_loop()

    assert first is not second
