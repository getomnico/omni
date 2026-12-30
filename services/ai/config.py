import os
import sys
from pathlib import Path
from urllib.parse import quote_plus
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


def get_required_env(key: str) -> str:
    """Get required environment variable with validation. Empty strings are treated as absent."""
    value = os.getenv(key)
    if not value or value.strip() == "":
        print(
            f"ERROR: Required environment variable '{key}' is not set", file=sys.stderr
        )
        print(
            "Please set this variable in your .env file or environment", file=sys.stderr
        )
        sys.exit(1)
    return value


def get_database_login(key: str) -> str:
    """Get a part of the database login from its environment variable, or else from the file
    with the same name in DATABASE_LOGIN_DIR, where the migrator saves the login for the
    services."""
    directory = os.getenv("DATABASE_LOGIN_DIR")
    if os.getenv(key, "").strip() or not directory:
        return get_required_env(key)
    value = (Path(directory) / key).read_text().strip()
    if not value:
        raise RuntimeError(f"{key} in {directory} is empty")
    return value


def get_optional_env(key: str, default: str) -> str:
    """Get optional environment variable with default. Empty strings are treated as absent."""
    value = os.getenv(key)
    if value is None or value.strip() == "":
        return default
    return value


def validate_port(port_str: str) -> int:
    """Validate port number"""
    try:
        port = int(port_str)
        if port < 1 or port > 65535:
            raise ValueError("Port must be between 1 and 65535")
        return port
    except ValueError as e:
        print(f"ERROR: Invalid port number '{port_str}': {e}", file=sys.stderr)
        sys.exit(1)


def get_env_flag(key: str, default: bool) -> bool:
    value = os.getenv(key)
    if value is None or value.strip() == "":
        return default
    normalized = value.strip().lower()
    if normalized in ("true", "1", "yes", "on"):
        return True
    if normalized in ("false", "0", "no", "off"):
        return False
    print(f"ERROR: {key}={value!r} must be true or false", file=sys.stderr)
    sys.exit(1)


def get_env_positive_int(key: str, default: int) -> int:
    value = get_optional_env(key, str(default))
    try:
        number = int(value)
    except ValueError:
        number = 0
    if number < 1:
        print(
            f"ERROR: {key}={value!r} must be a positive whole number", file=sys.stderr
        )
        sys.exit(1)
    return number


# Load and validate configuration
PORT = validate_port(get_required_env("PORT"))
MODEL_PATH = get_required_env("MODEL_PATH")
REDIS_URL = get_required_env("REDIS_URL")
# Must stay above the 15 s blocking read that streaming/run.py uses to
# heartbeat idle streams.
REDIS_SOCKET_TIMEOUT_SECONDS = float(
    get_optional_env("REDIS_SOCKET_TIMEOUT_SECONDS", "30")
)
REDIS_CONNECT_TIMEOUT_SECONDS = float(
    get_optional_env("REDIS_CONNECT_TIMEOUT_SECONDS", "5")
)

# Database connection settings (exported so consumers like the memory
# bootstrap don't have to re-read os.environ).
DATABASE_HOST = get_required_env("DATABASE_HOST")
DATABASE_USERNAME = get_database_login("DATABASE_USERNAME")
DATABASE_NAME = get_required_env("DATABASE_NAME")
DATABASE_PASSWORD = get_database_login("DATABASE_PASSWORD")
DATABASE_PORT = validate_port(get_optional_env("DATABASE_PORT", "5432"))
DATABASE_URL = (
    f"postgresql://{quote_plus(DATABASE_USERNAME)}:{quote_plus(DATABASE_PASSWORD)}"
    f"@{DATABASE_HOST}:{DATABASE_PORT}/{DATABASE_NAME}"
)

# Embedding configuration (provider config is in DB; only window size remains here)
EMBEDDING_MAX_MODEL_LEN = int(get_optional_env("EMBEDDING_MAX_MODEL_LEN", "8192"))

DEFAULT_MAX_TOKENS = int(get_optional_env("DEFAULT_MAX_TOKENS", "32768"))

# AWS configuration (used by online Bedrock embedding/LLM providers)
AWS_REGION = get_optional_env("AWS_REGION", "")  # Optional, auto-detected in ECS

# Conversation compaction
MAX_CONVERSATION_INPUT_TOKENS = int(
    get_optional_env("MAX_CONVERSATION_INPUT_TOKENS", "150000")
)
COMPACTION_RECENT_MESSAGES_COUNT = int(
    get_optional_env("COMPACTION_RECENT_MESSAGES_COUNT", "20")
)
COMPACTION_SUMMARY_MAX_TOKENS = int(
    get_optional_env("COMPACTION_SUMMARY_MAX_TOKENS", "2000")
)
ENABLE_CONVERSATION_COMPACTION = (
    get_optional_env("ENABLE_CONVERSATION_COMPACTION", "true").lower() == "true"
)
# Agent configuration
AGENT_MAX_ITERATIONS = int(get_optional_env("AGENT_MAX_ITERATIONS", "50"))
SUBAGENT_MAX_TASKS = int(get_optional_env("SUBAGENT_MAX_TASKS", "4"))
SUBAGENT_MAX_CONCURRENT = int(get_optional_env("SUBAGENT_MAX_CONCURRENT", "4"))
# Across all chats in this process. Sub-agents share the database pool (20
# connections), so this keeps a burst of delegating chats from starving it.
SUBAGENT_MAX_CONCURRENT_GLOBAL = int(
    get_optional_env("SUBAGENT_MAX_CONCURRENT_GLOBAL", "12")
)
SUBAGENT_MAX_DELEGATE_CALLS = int(get_optional_env("SUBAGENT_MAX_DELEGATE_CALLS", "3"))
SUBAGENT_MAX_ITERATIONS = int(get_optional_env("SUBAGENT_MAX_ITERATIONS", "15"))
SUBAGENT_TIMEOUT_SECONDS = int(get_optional_env("SUBAGENT_TIMEOUT_SECONDS", "300"))
SUBAGENT_MAX_REPORT_WORDS = int(get_optional_env("SUBAGENT_MAX_REPORT_WORDS", "2000"))
SUBAGENT_MAX_MESSAGES = int(get_optional_env("SUBAGENT_MAX_MESSAGES", "10"))
SUBAGENT_MAX_MESSAGE_CHARS = int(get_optional_env("SUBAGENT_MAX_MESSAGE_CHARS", "4000"))
SUBAGENT_REPLY_WAIT_SECONDS = int(
    get_optional_env("SUBAGENT_REPLY_WAIT_SECONDS", "120")
)
CONNECTOR_MANAGER_URL = get_required_env("CONNECTOR_MANAGER_URL")
SANDBOX_URL: str | None = os.getenv("SANDBOX_URL") or None


# Content extraction for connectors (POST /extract): processes that read files
# per omni-ai worker process, so AI_WORKERS times this in all.
AI_EXTRACTION_WORKERS = get_env_positive_int("AI_EXTRACTION_WORKERS", 2)
DOCLING_URL: str | None = os.getenv("DOCLING_URL") or None
# OCR of scanned PDFs, and of image files when OCR_IMAGES_ENABLED is set.
OCR_ENABLED = get_env_flag("OCR_ENABLED", True)
# Tesseract language codes joined with '+'; each needs its language pack in
# the image (build argument OCR_LANGUAGE_PACKS).
OCR_LANGUAGES = get_optional_env("OCR_LANGUAGES", "eng").strip()
OCR_DPI = get_env_positive_int("OCR_DPI", 300)
OCR_MAX_PAGES = get_env_positive_int("OCR_MAX_PAGES", 20)
OCR_MIN_PAGE_TEXT_CHARS = get_env_positive_int("OCR_MIN_PAGE_TEXT_CHARS", 50)
OCR_TIMEOUT_SECONDS = get_env_positive_int("OCR_TIMEOUT_SECONDS", 600)
OCR_IMAGES_ENABLED = get_env_flag("OCR_IMAGES_ENABLED", False)
OCR_IMAGE_MIN_BYTES = get_env_positive_int("OCR_IMAGE_MIN_BYTES", 30 * 1024)
OCR_IMAGE_MIN_WORDS = get_env_positive_int("OCR_IMAGE_MIN_WORDS", 15)

# Route manual chats too, on their first message, and only log the decision.
MODEL_ROUTING_SHADOW_MODE = (
    get_optional_env("MODEL_ROUTING_SHADOW_MODE", "false").lower() == "true"
)

# Usage rollup: raw token_usage_events are added into hourly, daily and monthly
# totals, then aged out. Days and months are counted in USAGE_TIMEZONE.
USAGE_ROLLUP_INTERVAL_SECONDS = int(
    get_optional_env("USAGE_ROLLUP_INTERVAL_SECONDS", "60")
)
USAGE_TIMEZONE = get_optional_env("USAGE_TIMEZONE", "UTC")
try:
    ZoneInfo(USAGE_TIMEZONE)
except (ZoneInfoNotFoundError, ValueError):
    print(
        f"USAGE_TIMEZONE {USAGE_TIMEZONE!r} is not a known IANA time zone",
        file=sys.stderr,
    )
    sys.exit(1)
USAGE_EVENTS_RETENTION_DAYS = int(get_optional_env("USAGE_EVENTS_RETENTION_DAYS", "7"))
USAGE_HOURLY_RETENTION_DAYS = int(get_optional_env("USAGE_HOURLY_RETENTION_DAYS", "90"))
USAGE_DAILY_RETENTION_DAYS = int(get_optional_env("USAGE_DAILY_RETENTION_DAYS", "730"))

# Background agent scheduler
AGENT_SCHEDULER_POLL_INTERVAL = int(
    get_optional_env("AGENT_SCHEDULER_POLL_INTERVAL", "30")
)  # seconds
AGENT_MAX_CONCURRENT_RUNS = int(get_optional_env("AGENT_MAX_CONCURRENT_RUNS", "3"))
AGENT_RUN_LEASE_SECONDS = int(get_optional_env("AGENT_RUN_LEASE_SECONDS", "300"))
AGENT_RUN_HEARTBEAT_INTERVAL_SECONDS = int(
    get_optional_env("AGENT_RUN_HEARTBEAT_INTERVAL_SECONDS", "30")
)
AGENT_RUN_CLAIM_POLL_INTERVAL_SECONDS = int(
    get_optional_env("AGENT_RUN_CLAIM_POLL_INTERVAL_SECONDS", "5")
)
AGENT_RUN_STALE_RECOVERY_INTERVAL_SECONDS = int(
    get_optional_env("AGENT_RUN_STALE_RECOVERY_INTERVAL_SECONDS", "30")
)
AGENT_RUN_MAX_ATTEMPTS = int(get_optional_env("AGENT_RUN_MAX_ATTEMPTS", "3"))
AGENT_RUN_BACKOFF_SECONDS = tuple(
    int(part.strip())
    for part in get_optional_env("AGENT_RUN_BACKOFF_SECONDS", "30,120,300").split(",")
    if part.strip()
)
