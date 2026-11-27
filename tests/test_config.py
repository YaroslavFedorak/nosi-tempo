import os

import pytest
from cryptography.fernet import Fernet

from nosi_tempo import config


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    # load_env пише просто в os.environ, тож після кожного тесту повертаємо середовище як було
    saved = dict(os.environ)
    monkeypatch.setattr(config, "ENV_FILE", tmp_path / ".env")
    yield
    os.environ.clear()
    os.environ.update(saved)


def test_empty_values_in_env_file_do_not_wipe_real_ones(tmp_path):
    # .env.example містить «LOG_FILE=» і «BOT_TOKEN=»: раніше вони прибирали лог і справжній токен
    os.environ.update(LOG_FILE="/var/log/bot.log", BOT_TOKEN="1:real")
    os.environ.pop("TZ_NAME", None)
    (tmp_path / ".env").write_text("BOT_TOKEN=\nLOG_FILE=\nTZ_NAME=Europe/Kyiv\n", encoding="utf-8")
    config.load_env()
    assert os.environ["LOG_FILE"] == "/var/log/bot.log"
    assert os.environ["BOT_TOKEN"] == "1:real"
    assert os.environ["TZ_NAME"] == "Europe/Kyiv"


def test_env_file_wins_over_environment(tmp_path):
    os.environ["BOT_TOKEN"] = "1:old"
    (tmp_path / ".env").write_text("﻿BOT_TOKEN=2:new\r\n", encoding="utf-8")  # Блокнот: BOM і CRLF
    config.load_env()
    assert os.environ["BOT_TOKEN"] == "2:new"


def test_empty_settings_fall_back_to_defaults_and_paths_are_relative_to_project(tmp_path):
    os.environ.update(
        BOT_TOKEN="123:abc", TZ_NAME="", GEMINI_MODEL="", OPENAI_BASE_URL="",
        DB_PATH="custom/x.db", LOG_FILE="logs/bot.log", SECRET_KEY="будь-який довгий випадковий рядок",
    )
    s = config.load_settings()
    assert s.tz.key == "Europe/Kyiv"
    assert s.gemini_model == config.DEFAULTS["GEMINI_MODEL"]
    assert s.openai_base_url == "https://api.openai.com/v1"
    assert s.db_path == config.ROOT / "custom" / "x.db"
    assert s.log_file == str(config.ROOT / "logs" / "bot.log")
    Fernet(s.secret_key)  # рядок перетворився на справжній ключ Fernet


def test_secret_key_file_is_created_once(tmp_path):
    os.environ.update(BOT_TOKEN="123:abc", DB_PATH=str(tmp_path / "data" / "t.db"))
    os.environ.pop("SECRET_KEY", None)
    first = config.load_settings().secret_key
    assert (tmp_path / "data" / "secret.key").read_bytes() == first
    assert config.load_settings().secret_key == first
    real = Fernet.generate_key()
    assert config._fernet_key(real) == real


@pytest.mark.parametrize(
    "env, message",
    [
        ({"BOT_TOKEN": ""}, "BOT_TOKEN порожній"),
        ({"BOT_TOKEN": "встав сюди токен"}, "123456789:AAH"),
        ({"BOT_TOKEN": "123:abc", "TZ_NAME": "Kyiv"}, "TZ_NAME='Kyiv'"),
    ],
)
def test_config_errors_say_what_to_fix(tmp_path, env, message):
    os.environ.update({"SECRET_KEY": "x" * 40, "DB_PATH": str(tmp_path / "t.db"), "TZ_NAME": "Europe/Kyiv", **env})
    with pytest.raises(config.ConfigError, match=message):
        config.load_settings()


def test_env_saved_as_txt_is_pointed_out(tmp_path):
    (tmp_path / ".env.txt").write_text("BOT_TOKEN=1:x", encoding="utf-8")
    os.environ.update(BOT_TOKEN="", SECRET_KEY="x" * 40, DB_PATH=str(tmp_path / "t.db"))
    with pytest.raises(config.ConfigError, match=r"\.env\.txt"):
        config.load_settings()
