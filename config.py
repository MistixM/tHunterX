"""Settings, read from a .env file."""
from dataclasses import dataclass
from pathlib import Path

REQUIRED = ("TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID", "API_KEY", "PORT")


class ConfigError(Exception):
    pass


@dataclass(frozen=True)
class Config:
    bot_token: str
    chat_id: str
    api_key: str
    port: int
    host: str
    db_path: str
    telegram_api_base: str
    telegram_rate_per_minute: int


def read_env(path):
    values = {}
    for line in Path(path).read_text(encoding="utf-8-sig").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        values[key.strip()] = value
    return values


def load_config(path):
    path = Path(path)
    if not path.is_file():
        raise ConfigError(f"{path} not found: copy .env.example to .env and fill it in")
    env = read_env(path)
    missing = [key for key in REQUIRED if not env.get(key)]
    if missing:
        raise ConfigError("missing in .env: " + ", ".join(missing))
    try:
        port = int(env["PORT"])
    except ValueError:
        port = -1
    if not 0 <= port <= 65535:
        raise ConfigError("PORT must be a number from 0 to 65535")
    try:
        rate = int(env.get("TELEGRAM_RATE_PER_MINUTE") or 20)
    except ValueError:
        rate = 0
    if rate < 1:
        raise ConfigError("TELEGRAM_RATE_PER_MINUTE must be a positive integer")
    # A relative DB path is resolved from the .env folder, so duplicates are
    # still found when the service is started from another directory.
    db_path = path.resolve().parent / (env.get("DB_PATH") or "leads.db")
    return Config(
        bot_token=env["TELEGRAM_BOT_TOKEN"],
        chat_id=env["TELEGRAM_CHAT_ID"],
        api_key=env["API_KEY"],
        port=port,
        host=env.get("HOST") or "127.0.0.1",
        db_path=str(db_path),
        telegram_api_base=(env.get("TELEGRAM_API_BASE") or "https://api.telegram.org").rstrip("/"),
        telegram_rate_per_minute=rate,
    )
