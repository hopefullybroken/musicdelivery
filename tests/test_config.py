from pathlib import Path

import pytest

from playlist_bot.config import Settings

ENV_EXAMPLE = Path(__file__).resolve().parents[1] / ".env.example"


def _settings_from(tmp_path, monkeypatch, body: str) -> Settings:
    # Values must come from the file alone, not from the shell running pytest.
    for name in Settings.model_fields:
        monkeypatch.delenv(name.upper(), raising=False)
    env_file = tmp_path / ".env"
    env_file.write_text(body, encoding="utf-8")
    return Settings(_env_file=env_file)


def test_env_example_loads_as_shipped(tmp_path, monkeypatch):
    settings = _settings_from(tmp_path, monkeypatch, ENV_EXAMPLE.read_text(encoding="utf-8"))

    assert settings.youtube_api_keys == []
    assert settings.get_youtube_api_keys() == []
    assert settings.admin_ids == []
    assert settings.use_inline_worker is True
    assert settings.channel_id == ""
    assert settings.database_url.startswith("sqlite+aiosqlite://")


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("", []),
        ("123", [123]),
        ("111,222", [111, 222]),
        (" 111 , 222 ,", [111, 222]),
        ("[111, 222]", [111, 222]),
        ("[]", []),
    ],
)
def test_admin_ids_formats(tmp_path, monkeypatch, raw, expected):
    settings = _settings_from(tmp_path, monkeypatch, f"BOT_TOKEN=x\nADMIN_IDS={raw}\n")

    assert settings.admin_ids == expected


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("", []),
        ("key1", ["key1"]),
        ("key1,key2", ["key1", "key2"]),
        ("key1, key2, ", ["key1", "key2"]),
        ('["key1", "key2"]', ["key1", "key2"]),
    ],
)
def test_youtube_api_keys_formats(tmp_path, monkeypatch, raw, expected):
    settings = _settings_from(tmp_path, monkeypatch, f"BOT_TOKEN=x\nYOUTUBE_API_KEYS={raw}\n")

    assert settings.youtube_api_keys == expected


def test_single_youtube_key_is_combined_with_rotation_list(tmp_path, monkeypatch):
    settings = _settings_from(
        tmp_path,
        monkeypatch,
        "BOT_TOKEN=x\nYOUTUBE_API_KEY=main\nYOUTUBE_API_KEYS=extra1,main,extra2\n",
    )

    assert settings.get_youtube_api_keys() == ["extra1", "main", "extra2"]


def test_only_bot_token_is_required(tmp_path, monkeypatch):
    settings = _settings_from(tmp_path, monkeypatch, "BOT_TOKEN=x\n")

    assert settings.channel_id == ""
    assert settings.use_inline_worker is True
    assert settings.database_url.startswith("sqlite+aiosqlite://")
    assert settings.spotify_client_id == ""
    assert settings.youtube_api_keys == []
