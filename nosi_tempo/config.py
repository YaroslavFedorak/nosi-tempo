from __future__ import annotations

import base64
import hashlib
import os
from dataclasses import dataclass
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from cryptography.fernet import Fernet
from dotenv import dotenv_values

ROOT = Path(__file__).resolve().parent.parent
ENV_FILE = ROOT / ".env"

DEFAULTS = {
    "TZ_NAME": "Europe/Kyiv",
    "ANTHROPIC_MODEL": "claude-haiku-5-5",
    "OPENAI_MODEL": "gpt-5-mini",
    "OPENAI_BASE_URL": "https://api.openai.com/v1",
    "GEMINI_MODEL": "gemini-flash-latest,gemini-3-flash-preview,gemini-flash-lite-latest",
}


class ConfigError(Exception):
    """Помилка налаштувань, яку людина може виправити сама: текст пояснює, що саме зробити."""


@dataclass(frozen=True)
class Settings:
    bot_token: str
    tz: ZoneInfo
    db_path: Path
    secret_key: bytes

    anthropic_model: str
    openai_model: str
    openai_base_url: str
    gemini_model: str
    log_file: str = ""


def load_env(path: Path | None = None) -> None:
    # значення з .env важливіші за змінні середовища, але порожній рядок (як у .env.example)
    # нічого не затирає: інакше «LOG_FILE=» прибирав би лог, а «BOT_TOKEN=» — справжній токен
    path = path or ENV_FILE
    if not path.is_file():
        return
    for key, value in dotenv_values(path).items():
        if value is not None and value.strip():
            os.environ[key] = value.strip()


def env(name: str) -> str:
    return (os.environ.get(name) or "").strip() or DEFAULTS.get(name, "")


def project_path(value: str) -> Path:
    # відносні шляхи рахуємо від папки проєкту, а не від того, звідки запустили бота
    path = Path(value).expanduser()
    return path if path.is_absolute() else ROOT / path


def log_file() -> str:
    value = env("LOG_FILE")
    return str(project_path(value)) if value else ""


def _fernet_key(raw: bytes) -> bytes:
    raw = raw.strip()
    try:
        Fernet(raw)
        return raw
    except (ValueError, TypeError):
        # підходить і будь-який довгий випадковий рядок: робимо з нього ключ потрібного формату
        return base64.urlsafe_b64encode(hashlib.sha256(raw).digest())


def _secret_key(db_path: Path) -> bytes:
    # ключем шифруються API-ключі користувачів; якщо його не задано, створюємо один раз поруч із базою
    raw = env("SECRET_KEY")
    if raw:
        return _fernet_key(raw.encode())
    path = db_path.parent / "secret.key"
    if path.is_file() and path.read_bytes().strip():
        return _fernet_key(path.read_bytes())
    path.parent.mkdir(parents=True, exist_ok=True)
    key = Fernet.generate_key()
    path.write_bytes(key)
    return key


def _token() -> str:
    token = env("BOT_TOKEN").strip("\"' ")
    if not token:
        hint = f"Створи файл {ENV_FILE} (скопіюй .env.example) і встав токен від @BotFather."
        if not ENV_FILE.exists() and ENV_FILE.with_name(".env.txt").exists():
            hint = "Файл збережено як .env.txt — перейменуй його на .env (без .txt)."
        raise ConfigError(f"BOT_TOKEN порожній. {hint}")
    left, sep, right = token.partition(":")
    if not sep or not left.isdigit() or not right or any(c.isspace() for c in token):
        raise ConfigError(
            "BOT_TOKEN має вигляд 123456789:AAH... — скопіюй його з @BotFather повністю, без пробілів і лапок."
        )
    return token


def _tz() -> ZoneInfo:
    name = env("TZ_NAME")
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise ConfigError(
            f"Невідомий часовий пояс TZ_NAME={name!r}. Приклад: Europe/Kyiv. "
            "Якщо пояс правильний, встанови залежності: pip install -r requirements.txt (потрібен пакет tzdata)."
        ) from exc


def load_settings() -> Settings:
    load_env()
    db_path = project_path(env("DB_PATH")) if env("DB_PATH") else ROOT / "data" / "tempo.db"
    return Settings(
        bot_token=_token(),
        tz=_tz(),
        db_path=db_path,
        secret_key=_secret_key(db_path),
        anthropic_model=env("ANTHROPIC_MODEL"),
        openai_model=env("OPENAI_MODEL"),
        openai_base_url=env("OPENAI_BASE_URL").rstrip("/"),
        gemini_model=env("GEMINI_MODEL"),
        log_file=log_file(),
    )
