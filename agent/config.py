"""Sozlamalar: hammasi muhit o'zgaruvchilaridan (GitHub Secrets / Variables) olinadi."""
import os
import re
from datetime import time, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BRAND_FILE = ROOT / "brand.md"
HISTORY_FILE = ROOT / "data" / "history.jsonl"
QUEUE_FILE = ROOT / "data" / "queue.json"
TZ = timezone(timedelta(hours=5))  # Toshkent vaqti (yozgi vaqt yo'q)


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


def _count(name: str, default: int, lo: int = 0, hi: int = 5) -> int:
    try:
        return max(lo, min(hi, int(os.environ.get(name, "").strip() or default)))
    except ValueError:
        return default


def posts_per_day() -> int:
    return _count("POSTS_PER_DAY", 1)


def quizzes_per_day() -> int:
    return _count("QUIZZES_PER_DAY", 1)


def publish_times() -> list[time]:
    """Navbatdagi postlar chiqadigan vaqtlar (Toshkent). "off" bo'lsa, ✅ darhol joylaydi."""
    raw = os.environ.get("PUBLISH_TIMES", "").strip() or "09:00,19:00"
    if raw.lower() in ("off", "0", "yoq", "yo'q", "none"):
        return []
    times = set()
    for part in re.split(r"[,\s;]+", raw):
        m = re.fullmatch(r"(\d{1,2})[:.](\d{2})", part)
        if m and int(m[1]) < 24 and int(m[2]) < 60:
            times.add(time(int(m[1]), int(m[2])))
    return sorted(times)


def brand() -> str:
    return BRAND_FILE.read_text(encoding="utf-8")


def card_brand() -> tuple[str, str]:
    """Rasm sarlavhasi uchun brend nomi va kanal @nomi (brand.md dan olinadi)."""
    text = brand()
    name = os.environ.get("CARD_TITLE", "").strip()
    if not name:
        m = re.search(r"^\s*-\s*Brend:\s*(.+)$", text, re.M)
        name = m[1].strip() if m else ""
    m = re.search(r"^\s*-\s*Kanal:.*?(@\w+)", text, re.M)
    return name, (m[1] if m else "")
