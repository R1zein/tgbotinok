import os
from dataclasses import dataclass

from dotenv import load_dotenv


DEFAULT_CHAT_MAX_TOKENS = 2048


def _int(name: str, default: int) -> int:
    raw = os.getenv(name, "").strip()
    return int(raw) if raw else default


def _float(name: str, default: float) -> float:
    raw = os.getenv(name, "").strip()
    return float(raw) if raw else default


@dataclass(frozen=True)
class Config:
    bot_token: str
    admin_ids: frozenset[int]
    db_path: str
    api_id: int | None
    api_hash: str | None
    userbot_session: str | None
    userbot_min_delay: float
    gift_poll_interval: int
    username_check_delay: float
    username_cycle_interval: int
    max_usernames: int
    business_cache_days: int
    proxy: str | None = None
    ai_api_key: str | None = None
    ai_base_url: str = "https://api.deepseek.com"
    ai_code_model: str | None = None
    ai_model: str = "deepseek-chat"
    ai_chat_tokens: int = DEFAULT_CHAT_MAX_TOKENS
    ai_code_tokens: int = 2400
    ai_daily_limit: int = 2000
    ai_timeout: int = 120
    ai_name: str = "esg"
    stt_backend: str = "local"           # local (Whisper на сервере) | api | off
    stt_model: str = "base"
    stt_api_key: str | None = None
    stt_base_url: str = "https://api.openai.com/v1"
    stt_language: str | None = None
    stt_max_seconds: int = 300
    stt_model_dir: str = "data/whisper"
    stt_timeout: int = 240
    esgram_owner_id: int = 0

    @property
    def ai_configured(self) -> bool:
        return bool(self.ai_api_key)

    @property
    def userbot_configured(self) -> bool:
        return bool(self.api_id and self.api_hash and self.userbot_session)


def load_config() -> Config:
    load_dotenv()
    token = os.getenv("BOT_TOKEN", "").strip()
    if not token:
        raise RuntimeError("BOT_TOKEN не задан (см. .env.example)")
    admins = frozenset(
        int(x) for x in os.getenv("ADMIN_IDS", "").replace(" ", "").split(",") if x
    )
    api_id = os.getenv("API_ID", "").strip()
    owner = _int("ESGRAM_OWNER_ID", 0)
    if not 0 <= owner <= 2**63 - 1:
        raise ValueError("Invalid ESGRAM_OWNER_ID")
    return Config(
        bot_token=token,
        admin_ids=admins | {owner} if owner else admins,
        esgram_owner_id=owner,
        db_path=os.getenv("DB_PATH", "data/bot.db"),
        api_id=int(api_id) if api_id else None,
        api_hash=os.getenv("API_HASH", "").strip() or None,
        userbot_session=os.getenv("USERBOT_SESSION", "").strip() or None,
        userbot_min_delay=_float("USERBOT_MIN_DELAY", 1.0),
        gift_poll_interval=_int("GIFT_POLL_INTERVAL", 30),
        username_check_delay=_float("USERNAME_CHECK_DELAY", 2.0),
        username_cycle_interval=_int("USERNAME_CYCLE_INTERVAL", 60),
        max_usernames=_int("MAX_USERNAMES", 10),
        business_cache_days=_int("BUSINESS_CACHE_DAYS", 14),
        proxy=os.getenv("PROXY", "").strip() or None,
        ai_api_key=os.getenv("AI_API_KEY", "").strip() or os.getenv("DEEPSEEK_API_KEY", "").strip() or None,
        ai_base_url=os.getenv("AI_BASE_URL", "").strip() or "https://api.deepseek.com",
        ai_code_model=os.getenv("AI_CODE_MODEL", "").strip() or None,
        ai_model=os.getenv("AI_MODEL", "").strip() or "deepseek-chat",
        ai_chat_tokens=max(1, _int("AI_CHAT_MAX_TOKENS", DEFAULT_CHAT_MAX_TOKENS)),
        ai_code_tokens=max(1, _int("AI_CODE_MAX_TOKENS", 2400)),
        ai_daily_limit=_int("AI_DAILY_LIMIT", 2000),
        ai_timeout=_int("AI_TIMEOUT", 120),
        ai_name=os.getenv("AI_NAME", "").strip() or "esg",
        stt_backend=(os.getenv("STT_BACKEND", "").strip().lower() or "local"),
        stt_model=os.getenv("STT_MODEL", "").strip() or (
            "whisper-1" if os.getenv("STT_BACKEND", "").strip().lower() == "api" else "base"),
        stt_api_key=os.getenv("STT_API_KEY", "").strip() or None,
        stt_base_url=os.getenv("STT_BASE_URL", "").strip() or "https://api.openai.com/v1",
        stt_language=os.getenv("STT_LANGUAGE", "").strip() or None,
        stt_max_seconds=_int("STT_MAX_SECONDS", 300),
        stt_model_dir=os.getenv("STT_MODEL_DIR", "").strip() or "data/whisper",
        stt_timeout=_int("STT_TIMEOUT", 240),
    )
