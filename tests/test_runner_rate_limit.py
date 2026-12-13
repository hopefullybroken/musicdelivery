import pytest

from playlist_bot.processing import runner


@pytest.mark.asyncio
async def test_audio_sends_are_spaced_by_minimum_chat_interval(monkeypatch):
    now = 10.0
    sleeps: list[float] = []

    def monotonic() -> float:
        return now

    async def sleep(delay: float) -> None:
        nonlocal now
        sleeps.append(delay)
        now += delay

    class FakeBot:
        async def send_audio(self, **kwargs):
            pass

    monkeypatch.setattr(runner.time, "monotonic", monotonic)
    monkeypatch.setattr(runner.asyncio, "sleep", sleep)

    await runner._send_audio_rate_limited(FakeBot(), 123456789, {})
    await runner._send_audio_rate_limited(FakeBot(), 123456789, {})

    assert runner._TELEGRAM_CHAT_MESSAGE_INTERVAL == 1.1
    assert sleeps == [pytest.approx(1.1)]
