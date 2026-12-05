"""Platforma sozlamalari: muhit o'zgaruvchilaridan (Render Environment) olinadi.

Har bir mijozning (kanalning) sozlamalari esa bazada saqlanadi (db.py).
"""
import hashlib
import os
from datetime import timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BRAND_FILE = ROOT / "brand.md"                   # eski bitta kanalli sozlama (migrate.py ko'chiradi)
HISTORY_FILE = ROOT / "data" / "history.jsonl"   # eski post tarixi (migrate.py ko'chiradi)
TZ = timezone(timedelta(hours=5))  # Toshkent vaqti (yozgi vaqt yo'q)
KINDS = ("post", "test")
# Rasm dizaynlari (images.THEMES bilan bir xil): kod -> nomi
CARD_THEMES = {"daftar": "Daftar (oq, katakli)", "oq": "Oq (toza, minimal)", "krem": "Krem (iliq)",
               "pastel": "Pastel (binafsha-shaftoli)", "tun": "Tun (qorong'i)", "qogoz": "Qog'oz (chiziqli)",
               "doska": "Doska (yashil)", "okean": "Okean (havorang)", "yalpiz": "Yalpiz (nuqtali)",
               "quyosh": "Quyosh (sariq-to'q sariq)", "atirgul": "Atirgul (pushti)", "limon": "Limon (yashil tasma)",
               "kosmos": "Kosmos (qorong'i binafsha)", "dengiz": "Dengiz (to'q ko'k)", "grafit": "Grafit (qora-to'q sariq)"}


def _env(name: str) -> str:
    return os.environ.get(name, "").strip()


def _required(name: str) -> str:
    value = _env(name)
    if not value:
        raise SystemExit(f"{name} topilmadi. Uni Render → Environment'ga qo'shing.")
    return value


def telegram_token() -> str:
    return _required("TELEGRAM_BOT_TOKEN")


def admin_id() -> int:
    """Platforma egasi: mijozlarni boshqaradi (/mijozlar, /uzaytir) va yangi mijozlar haqida xabar oladi."""
    raw = _required("TELEGRAM_ADMIN_ID")
    try:
        return int(raw)
    except ValueError:
        raise SystemExit("TELEGRAM_ADMIN_ID raqam bo'lishi kerak (o'z ID'ingizni @userinfobot orqali bilib olasiz).")


def platform_owner() -> int | None:
    """Platforma egasining ID'si (xatosiz): uning o'z kanallari obunasiz, muddatsiz va cheklovsiz ishlaydi."""
    try:
        return int(_env("TELEGRAM_ADMIN_ID"))
    except ValueError:
        return None


def model() -> str:
    return _env("CLAUDE_MODEL") or "claude-haiku-5-5"


def reply_model() -> str:
    """Izohlarga javob yozadigan model (standart: asosiy model bilan bir xil)."""
    return _env("REPLY_MODEL") or model()


def database_url() -> str:
    return _env("DATABASE_URL")


def history_url() -> str:
    """Eski post tarixi (GitHub'dagi data/history.jsonl): faqat birinchi ko'chirishda o'qiladi."""
    return _env("HISTORY_URL")


def public_url() -> str:
    """Serverning tashqi manzili. Render buni o'zi beradi (RENDER_EXTERNAL_URL)."""
    return _env("PUBLIC_URL") or _env("RENDER_EXTERNAL_URL")


def webhook_secret() -> str:
    """Telegram webhook so'rovlarini tekshirish uchun maxfiy belgi (alohida berilmasa, tokendan hosil qilinadi)."""
    return _env("WEBHOOK_SECRET") or hashlib.sha256(("webhook:" + telegram_token()).encode()).hexdigest()[:48]


def brand() -> str:
    """Eski brend fayli (faqat ko'chirishda va brendsiz chaqiruvlarda)."""
    return BRAND_FILE.read_text(encoding="utf-8") if BRAND_FILE.exists() else ""
