"""Sozlamalar: hammasi muhit o'zgaruvchilaridan (GitHub Secrets) olinadi."""
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BRAND_FILE = ROOT / "brand.md"
HISTORY_FILE = ROOT / "data" / "history.jsonl"


def _required(name: str) -> str:
    value = os.environ.get(name, "").strip()
    if not value:
        raise SystemExit(f"{name} topilmadi. Uni GitHub → Settings → Secrets and variables → Actions'ga qo'shing.")
    return value


def telegram_token() -> str:
    return _required("TELEGRAM_BOT_TOKEN")


def channel_id() -> str:
    return _required("TELEGRAM_CHANNEL_ID")


def admin_id() -> int:
    raw = _required("TELEGRAM_ADMIN_ID")
    try:
        return int(raw)
    except ValueError:
        raise SystemExit("TELEGRAM_ADMIN_ID raqam bo'lishi kerak (o'z ID'ingizni @userinfobot orqali bilib olasiz).")


def model() -> str:
    return os.environ.get("CLAUDE_MODEL", "").strip() or "claude-sonnet-5-5"


def posts_per_day() -> int:
    try:
        return max(1, min(5, int(os.environ.get("POSTS_PER_DAY", "1"))))
    except ValueError:
        return 1


def brand() -> str:
    return BRAND_FILE.read_text(encoding="utf-8")
