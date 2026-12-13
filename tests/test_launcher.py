import asyncio
import importlib.util
import io
import json
import urllib.error
from pathlib import Path
from unittest.mock import AsyncMock

import pytest
from aiogram import Bot
from aiogram.exceptions import TelegramUnauthorizedError
from aiogram.methods import GetMe

from playlist_bot import main as bot_main
from playlist_bot.config import Settings
from playlist_bot.db import session as db_session

LAUNCHER_PATH = Path(__file__).resolve().parents[1] / "scripts" / "launcher.py"
VALID_TOKEN = "1234567890:AAH" + "x" * 32


@pytest.fixture
def launcher(tmp_path, monkeypatch):
    spec = importlib.util.spec_from_file_location("launcher_under_test", LAUNCHER_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    monkeypatch.setattr(module, "ENV_FILE", tmp_path / ".env")
    monkeypatch.setattr(module, "ENV_EXAMPLE", tmp_path / ".env.example")
    monkeypatch.setattr(module, "PYPROJECT", tmp_path / "pyproject.toml")
    monkeypatch.setattr(module, "INSTALL_STAMP", tmp_path / ".installed")
    monkeypatch.delenv("BOT_TOKEN", raising=False)
    return module


# ---------------------------------------------------------------------------
# .env handling
# ---------------------------------------------------------------------------


def test_token_is_written_without_touching_other_lines(launcher):
    text = "# comment\nBOT_TOKEN=your_bot_token_here\r\nADMIN_IDS=1\n"

    updated = launcher.with_env_value(text, "BOT_TOKEN", VALID_TOKEN)

    assert updated == f"# comment\nBOT_TOKEN={VALID_TOKEN}\nADMIN_IDS=1\n"
    assert launcher.read_env_value(updated, "BOT_TOKEN") == VALID_TOKEN


def test_missing_token_line_is_added(launcher):
    updated = launcher.with_env_value("ADMIN_IDS=1\n", "BOT_TOKEN", VALID_TOKEN)

    assert updated.splitlines() == [f"BOT_TOKEN={VALID_TOKEN}", "ADMIN_IDS=1"]


def test_commented_token_is_ignored(launcher):
    assert launcher.read_env_value("# BOT_TOKEN=old\nBOT_TOKEN=\n", "BOT_TOKEN") == ""


@pytest.mark.parametrize(
    ("token", "needed"),
    [
        ("", True),
        ("your_bot_token_here", True),
        ("123:short", True),
        ("not a token", True),
        (VALID_TOKEN, False),
    ],
)
def test_needs_token(launcher, token, needed):
    assert launcher.needs_token(token) is needed


def test_env_example_placeholder_needs_a_token(launcher):
    example = (LAUNCHER_PATH.parents[1] / ".env.example").read_text(encoding="utf-8")

    assert launcher.needs_token(launcher.read_env_value(example, "BOT_TOKEN"))


def test_env_file_is_created_from_example(launcher):
    launcher.ENV_EXAMPLE.write_text("BOT_TOKEN=your_bot_token_here\n", encoding="utf-8")

    launcher.ensure_env_file()

    assert launcher.ENV_FILE.read_text(encoding="utf-8") == "BOT_TOKEN=your_bot_token_here\n"


def test_placeholder_token_is_requested_and_saved(launcher, monkeypatch):
    launcher.ENV_FILE.write_text("BOT_TOKEN=your_bot_token_here\nADMIN_IDS=\n", encoding="utf-8")
    answers = iter(["not a token", VALID_TOKEN])
    prompts = []

    def fake_ask(prompt):
        prompts.append(prompt)
        return next(answers)

    monkeypatch.setattr(launcher, "ask_token", fake_ask)
    monkeypatch.setattr(launcher, "check_token_online", lambda token: None)

    launcher.ensure_token()

    assert (
        launcher.read_env_value(launcher.ENV_FILE.read_text(encoding="utf-8"), "BOT_TOKEN")
        == VALID_TOKEN
    )
    assert "does not look like a bot token" in prompts[1]


def test_rejected_token_in_env_is_replaced(launcher, monkeypatch):
    old = "999999999:AAH" + "y" * 32
    launcher.ENV_FILE.write_text(f"BOT_TOKEN={old}\n", encoding="utf-8")
    monkeypatch.setattr(launcher, "ask_token", lambda prompt: VALID_TOKEN)
    monkeypatch.setattr(launcher, "check_token_online", lambda token: token == VALID_TOKEN)

    launcher.ensure_token()

    assert (
        launcher.read_env_value(launcher.ENV_FILE.read_text(encoding="utf-8"), "BOT_TOKEN")
        == VALID_TOKEN
    )


def test_valid_token_is_kept_when_telegram_is_unreachable(launcher, monkeypatch):
    launcher.ENV_FILE.write_text(f"BOT_TOKEN={VALID_TOKEN}\n", encoding="utf-8")
    monkeypatch.setattr(launcher, "check_token_online", lambda token: None)
    monkeypatch.setattr(launcher, "ask_token", lambda prompt: pytest.fail("should not ask"))

    launcher.ensure_token()


def test_cancelled_token_prompt_stops_with_a_message(launcher, monkeypatch):
    launcher.ENV_FILE.write_text("BOT_TOKEN=\n", encoding="utf-8")
    monkeypatch.setattr(launcher, "ask_token", lambda prompt: None)

    with pytest.raises(launcher.LauncherError, match="without a token"):
        launcher.ensure_token()


# ---------------------------------------------------------------------------
# Telegram token check
# ---------------------------------------------------------------------------


def test_check_token_online_answers(launcher, monkeypatch):
    def ok(url, timeout):
        assert url == f"https://api.telegram.org/bot{VALID_TOKEN}/getMe"
        return io.BytesIO(json.dumps({"ok": True}).encode())

    monkeypatch.setattr(launcher.urllib.request, "urlopen", ok)
    assert launcher.check_token_online(VALID_TOKEN) is True

    def unauthorized(url, timeout):
        raise urllib.error.HTTPError(url, 401, "Unauthorized", {}, None)

    monkeypatch.setattr(launcher.urllib.request, "urlopen", unauthorized)
    assert launcher.check_token_online(VALID_TOKEN) is False

    def offline(url, timeout):
        raise urllib.error.URLError("no network")

    monkeypatch.setattr(launcher.urllib.request, "urlopen", offline)
    assert launcher.check_token_online(VALID_TOKEN) is None


# ---------------------------------------------------------------------------
# Dependencies and the run loop
# ---------------------------------------------------------------------------


def test_dependencies_are_reinstalled_when_pyproject_changes(launcher):
    launcher.PYPROJECT.write_text("v1", encoding="utf-8")
    assert not launcher.dependencies_installed()

    launcher.INSTALL_STAMP.write_text(launcher.dependencies_digest(), encoding="utf-8")
    assert launcher.dependencies_installed()

    launcher.PYPROJECT.write_text("v2", encoding="utf-8")
    assert not launcher.dependencies_installed()


def _fake_runs(launcher, monkeypatch, results):
    results = iter(results)
    monkeypatch.setattr(launcher, "run_bot_once", lambda: next(results))
    monkeypatch.setattr(launcher.time, "sleep", lambda seconds: None)


def test_clean_stop_ends_the_launcher(launcher, monkeypatch):
    _fake_runs(launcher, monkeypatch, [(0, 500.0)])

    assert launcher.run_bot() == 0


def test_crash_after_running_restarts_the_bot(launcher, monkeypatch):
    _fake_runs(launcher, monkeypatch, [(1, 3600.0), (0, 10.0)])

    assert launcher.run_bot() == 0


def test_crash_right_after_start_is_reported_not_looped(launcher, monkeypatch):
    _fake_runs(launcher, monkeypatch, [(1, 2.0)])

    assert launcher.run_bot() == 1


def test_bad_token_exit_asks_for_a_new_token(launcher, monkeypatch):
    _fake_runs(launcher, monkeypatch, [(launcher.EXIT_BAD_TOKEN, 1.0), (0, 10.0)])
    asked = []
    monkeypatch.setattr(launcher, "request_new_token", lambda reason=None: asked.append(reason))

    assert launcher.run_bot() == 0
    assert asked and "does not accept" in asked[0]


def test_exit_code_matches_the_bot(launcher):
    assert launcher.EXIT_BAD_TOKEN == bot_main.EXIT_BAD_TOKEN


# ---------------------------------------------------------------------------
# The bot reports a bad token with EXIT_BAD_TOKEN instead of a traceback
# ---------------------------------------------------------------------------


@pytest.fixture
def bot_settings(monkeypatch, tmp_path):
    def apply(token):
        settings = Settings(
            _env_file=None,
            bot_token=token,
            database_url=f"sqlite+aiosqlite:///{tmp_path / 'bot.db'}",
        )
        monkeypatch.setattr(bot_main, "get_settings", lambda: settings)
        monkeypatch.setattr(db_session, "get_settings", lambda: settings)
        monkeypatch.setattr(bot_main, "setup_logging", lambda: None)

    return apply


def test_main_exits_with_bad_token_code_for_placeholder(bot_settings):
    bot_settings("your_bot_token_here")

    assert asyncio.run(bot_main.main()) == bot_main.EXIT_BAD_TOKEN
    assert not db_session._ENGINES


def test_main_exits_with_bad_token_code_when_telegram_rejects(bot_settings, monkeypatch):
    bot_settings(VALID_TOKEN)
    rejected = TelegramUnauthorizedError(method=GetMe(), message="Unauthorized")
    monkeypatch.setattr(Bot, "get_me", AsyncMock(side_effect=rejected))

    assert asyncio.run(bot_main.main()) == bot_main.EXIT_BAD_TOKEN
    assert not db_session._ENGINES
