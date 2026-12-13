"""One-click starter for the bot, used by start.bat / start.command / start.sh.

It does everything a person would otherwise type in a terminal:
  1. creates a virtual environment in .venv (first run only);
  2. installs the bot into it, again whenever pyproject.toml changes;
  3. creates .env from .env.example and asks for the bot token if it is missing
     or Telegram rejects it;
  4. starts the bot and restarts it if it crashes after running for a while.

Only the standard library is used: this file runs before anything is installed.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request
import venv
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
VENV_DIR = ROOT / ".venv"
ENV_FILE = ROOT / ".env"
ENV_EXAMPLE = ROOT / ".env.example"
PYPROJECT = ROOT / "pyproject.toml"
INSTALL_STAMP = VENV_DIR / ".playlist-bot-installed"

MIN_PYTHON = (3, 12)
# Must match playlist_bot.main.EXIT_BAD_TOKEN.
EXIT_BAD_TOKEN = 2
# A crash sooner than this after start is a setup problem: restarting will not help.
QUICK_CRASH_SECONDS = 30
RESTART_DELAY_SECONDS = 5
MAX_TOKEN_ATTEMPTS = 3

TOKEN_PATTERN = re.compile(r"^\d{5,}:[A-Za-z0-9_-]{30,}$")
PLACEHOLDER_TOKENS = {"", "your_bot_token_here", "your_telegram_bot_token"}
TOKEN_PROMPT = (
    "Paste the token of your Telegram bot.\n\n"
    "Get it from @BotFather in Telegram: send /newbot, or /mybots and then API Token.\n"
    "It looks like 1234567890:AAH..."
)


class LauncherError(Exception):
    """A problem the person has to fix; shown without a traceback."""


def say(message: str) -> None:
    print(f"[start] {message}", flush=True)


# --------------------------------------------------------------------------
# Virtual environment and dependencies
# --------------------------------------------------------------------------


def venv_python() -> Path:
    if os.name == "nt":
        return VENV_DIR / "Scripts" / "python.exe"
    return VENV_DIR / "bin" / "python"


def ensure_venv() -> None:
    if venv_python().exists():
        return
    say("First start: creating a private Python environment in .venv ...")
    if VENV_DIR.exists():
        # A half-created environment from an interrupted first start.
        shutil.rmtree(VENV_DIR)
    try:
        venv.create(VENV_DIR, with_pip=True)
    except Exception as exc:
        hint = ""
        if sys.platform.startswith("linux"):
            hint = " On Ubuntu/Debian install it with: sudo apt install python3-venv"
        raise LauncherError(f"Could not create the Python environment: {exc}.{hint}") from exc


def dependencies_digest() -> str:
    return hashlib.sha256(PYPROJECT.read_bytes()).hexdigest()


def dependencies_installed() -> bool:
    try:
        return INSTALL_STAMP.read_text(encoding="utf-8").strip() == dependencies_digest()
    except OSError:
        return False


def ensure_dependencies() -> None:
    if dependencies_installed():
        return
    say("Installing the bot and its libraries (a few minutes the first time) ...")
    command = [
        str(venv_python()),
        "-m",
        "pip",
        "install",
        "--disable-pip-version-check",
        "--editable",
        str(ROOT),
    ]
    if subprocess.run(command, cwd=ROOT, check=False).returncode != 0:
        raise LauncherError(
            "Installing failed (see the messages above). "
            "Check your internet connection and start again."
        )
    INSTALL_STAMP.write_text(dependencies_digest(), encoding="utf-8")
    say("Installed.")


# --------------------------------------------------------------------------
# .env and the bot token
# --------------------------------------------------------------------------


def read_env_value(text: str, name: str) -> str:
    value = ""
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith(f"{name}="):
            value = stripped[len(name) + 1 :].strip().strip("'\"").strip()
    return value


def with_env_value(text: str, name: str, value: str) -> str:
    """Return ``text`` with ``name=value`` set, keeping every other line."""
    lines = text.splitlines()
    replaced = False
    for index, line in enumerate(lines):
        if line.strip().startswith(f"{name}="):
            lines[index] = f"{name}={value}"
            replaced = True
    if not replaced:
        lines.insert(0, f"{name}={value}")
    return "\n".join(lines) + "\n"


def looks_like_token(token: str) -> bool:
    return bool(TOKEN_PATTERN.match(token))


def needs_token(token: str) -> bool:
    return token in PLACEHOLDER_TOKENS or not looks_like_token(token)


def check_token_online(token: str) -> bool | None:
    """True/False when Telegram answered, None when it could not be reached."""
    url = f"https://api.telegram.org/bot{token}/getMe"
    try:
        with urllib.request.urlopen(url, timeout=10) as response:
            return bool(json.load(response).get("ok"))
    except urllib.error.HTTPError as exc:
        if exc.code in (401, 404):
            return False
        return None
    except (urllib.error.URLError, TimeoutError, OSError, ValueError):
        return None


_NO_GUI = object()


def _ask_with_window(prompt: str):
    try:
        import tkinter
        from tkinter import simpledialog
    except ImportError:
        return _NO_GUI
    try:
        root = tkinter.Tk()
    except tkinter.TclError:  # No screen, e.g. over SSH.
        return _NO_GUI
    try:
        root.withdraw()
        root.attributes("-topmost", True)
        return simpledialog.askstring("Playlist Bot", prompt, parent=root)
    finally:
        root.destroy()


def ask_token(prompt: str) -> str | None:
    answer = _ask_with_window(prompt)
    if answer is _NO_GUI:
        print()
        print(prompt)
        try:
            answer = input("Token: ")
        except EOFError:
            answer = None
    if answer is None:
        return None
    return answer.strip().strip("'\"").strip()


def ensure_env_file() -> None:
    if ENV_FILE.exists():
        return
    if not ENV_EXAMPLE.exists():
        raise LauncherError(".env.example is missing. Unzip the whole project again.")
    shutil.copyfile(ENV_EXAMPLE, ENV_FILE)
    say("Created .env with the default settings.")


def request_new_token(reason: str | None = None) -> None:
    prompt = TOKEN_PROMPT if reason is None else f"{reason}\n\n{TOKEN_PROMPT}"
    for _ in range(MAX_TOKEN_ATTEMPTS):
        token = ask_token(prompt)
        if token is None:
            raise LauncherError(
                "The bot cannot start without a token. Start again when you have it."
            )
        if not looks_like_token(token):
            prompt = f"That does not look like a bot token.\n\n{TOKEN_PROMPT}"
            continue
        if check_token_online(token) is False:
            prompt = f"Telegram does not accept this token.\n\n{TOKEN_PROMPT}"
            continue
        text = ENV_FILE.read_text(encoding="utf-8")
        ENV_FILE.write_text(with_env_value(text, "BOT_TOKEN", token), encoding="utf-8")
        say("Saved the token in .env.")
        return
    raise LauncherError("No valid token was entered.")


def ensure_token() -> None:
    token = read_env_value(ENV_FILE.read_text(encoding="utf-8"), "BOT_TOKEN")
    if os.environ.get("BOT_TOKEN"):
        # A token from the environment wins over .env (see playlist_bot.config).
        token = os.environ["BOT_TOKEN"].strip()
    if needs_token(token):
        request_new_token()
    elif check_token_online(token) is False:
        if os.environ.get("BOT_TOKEN"):
            raise LauncherError("Telegram rejects the BOT_TOKEN set in your environment variables.")
        request_new_token("Telegram does not accept the token in .env.")


# --------------------------------------------------------------------------
# Running the bot
# --------------------------------------------------------------------------


def run_bot_once() -> tuple[int, float]:
    started = time.monotonic()
    process = subprocess.Popen([str(venv_python()), "-m", "playlist_bot.main"], cwd=ROOT)
    try:
        code = process.wait()
    except KeyboardInterrupt:
        # Ctrl+C reaches the bot too; give it time to close cleanly.
        try:
            process.wait(timeout=15)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()
        raise
    return code, time.monotonic() - started


def run_bot() -> int:
    while True:
        say("Starting the bot. Keep this window open; close it or press Ctrl+C to stop.")
        code, ran_for = run_bot_once()
        if code == 0:
            say("The bot stopped.")
            return 0
        if code == EXIT_BAD_TOKEN:
            if os.environ.get("BOT_TOKEN"):
                raise LauncherError(
                    "Telegram rejects the BOT_TOKEN set in your environment variables."
                )
            request_new_token("Telegram does not accept the token in .env.")
            continue
        if ran_for < QUICK_CRASH_SECONDS:
            say(f"The bot stopped with an error right after starting (code {code}).")
            say("Read the error above. If you cannot fix it, send it to whoever helps you.")
            return code
        say(
            f"The bot stopped unexpectedly (code {code}). Restarting in {RESTART_DELAY_SECONDS} s ..."
        )
        time.sleep(RESTART_DELAY_SECONDS)


def main() -> int:
    if sys.version_info < MIN_PYTHON:
        say("Python 3.12 or newer is needed. Install it from https://www.python.org/downloads/")
        return 1
    os.chdir(ROOT)
    try:
        ensure_venv()
        ensure_dependencies()
        ensure_env_file()
        ensure_token()
        return run_bot()
    except LauncherError as exc:
        say(str(exc))
        return 1
    except KeyboardInterrupt:
        say("Stopped.")
        return 0


if __name__ == "__main__":
    sys.exit(main())
