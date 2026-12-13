#!/usr/bin/env bash
# Start the bot: ./start.sh on Linux, or double-click start.command on macOS.
# The first start installs everything and asks for the bot token.
cd "$(dirname "$0")" || exit 1

find_python() {
  for candidate in python3.14 python3.13 python3.12 python3 python; do
    if command -v "$candidate" >/dev/null 2>&1 &&
      "$candidate" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 12) else 1)' 2>/dev/null; then
      echo "$candidate"
      return 0
    fi
  done
  return 1
}

pause_on_error() {
  # Keep a double-clicked Terminal window open so the error can be read.
  if [ -t 0 ]; then
    read -r -p "Press Enter to close this window..." _
  fi
}

PY="$(find_python)"
if [ -z "$PY" ]; then
  echo "Python 3.12 or newer is not installed."
  if [ "$(uname)" = "Darwin" ]; then
    echo "Install it from https://www.python.org/downloads/ (or: brew install python@3.12), then start again."
  else
    echo "Install it with your package manager, e.g.: sudo apt install python3 python3-venv"
  fi
  pause_on_error
  exit 1
fi

"$PY" scripts/launcher.py
status=$?
if [ "$status" -ne 0 ]; then
  pause_on_error
fi
exit "$status"
