"""Sozlamalar: hammasi muhit o'zgaruvchilaridan (GitHub Secrets / Variables, Render Environment) olinadi."""
import hashlib
import os
import re
from datetime import timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BRAND_FILE = ROOT / "brand.md"
HISTORY_FILE = ROOT / "data" / "history.jsonl"
TZ = timezone(timedelta(hours=5))  # Toshkent vaqti (yozgi vaqt yo'q)
KINDS = ("post", "test")


def _env(name: str) -> str:
    return os.environ.get(name, "").strip()


def _required(name: str) -> str:
    value = _env(name)
    if not value:
        raise SystemExit(f"{name} topilmadi. Uni GitHub Secrets'ga (yoki Render → Environment'ga) qo'shing.")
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
    return _env("CLAUDE_MODEL") or "claude-haiku-5-5"


def reply_model() -> str:
    """Izohlarga javob yozadigan model (standart: asosiy model bilan bir xil)."""
    return _env("REPLY_MODEL") or model()


def _int(name: str, default: int, lo: int, hi: int) -> int:
    try:
        return max(lo, min(hi, int(_env(name) or default)))
    except ValueError:
        return default


def reply_daily_limit() -> int:
    """Kuniga izohlar uchun Claude'ga ko'pi bilan nechta so'rov yuboriladi (xarajat chegarasi)."""
    return _int("REPLY_DAILY_LIMIT", 200, 0, 5000)


def auto_plan() -> list[str]:
    """Kun davomidagi avtomatik postlar tartibi, masalan "post,test,post,test"."""
    plan = [p for p in re.split(r"[,\s;]+", _env("AUTO_PLAN").lower()) if p in KINDS]
    return plan or ["post", "test", "post", "test"]


# .github/workflows/autopost.yml dagi cron vaqtlari (Toshkent): panelda "keyingi post" uchun.
AUTO_TIMES = [(8, 5), (13, 5), (17, 5), (21, 5)]


def database_url() -> str:
    """Postgres (masalan, Neon) manzili: panel sozlamalari va izohlar tarixi shu yerda saqlanadi."""
    return _env("DATABASE_URL")


def channel_link(mid: int) -> str:
    ch = _env("TELEGRAM_CHANNEL_ID")
    if ch.startswith("@"):
        return f"https://t.me/{ch[1:]}/{mid}"
    return f"https://t.me/c/{ch.removeprefix('-100')}/{mid}" if ch else ""


def history_url() -> str:
    """Serverda: GitHub'dagi post tarixi (avtomatik postlar mazmunini izohlarga javobda bilish uchun)."""
    return _env("HISTORY_URL")


def public_url() -> str:
    """Serverning tashqi manzili. Render buni o'zi beradi (RENDER_EXTERNAL_URL)."""
    return _env("PUBLIC_URL") or _env("RENDER_EXTERNAL_URL")


def webhook_secret() -> str:
    """Telegram webhook so'rovlarini tekshirish uchun maxfiy belgi (alohida berilmasa, tokendan hosil qilinadi)."""
    return _env("WEBHOOK_SECRET") or hashlib.sha256(("webhook:" + telegram_token()).encode()).hexdigest()[:48]


def brand() -> str:
    return BRAND_FILE.read_text(encoding="utf-8")


def card_brand() -> tuple[str, str]:
    """Rasm sarlavhasi uchun brend nomi va kanal @nomi (brand.md dan olinadi)."""
    text = brand()
    name = _env("CARD_TITLE")
    if not name:
        m = re.search(r"^\s*-\s*Brend:\s*(.+)$", text, re.M)
        name = m[1].strip() if m else ""
    m = re.search(r"^\s*-\s*Kanal:.*?(@\w+)", text, re.M)
    return name, (m[1] if m else "")
