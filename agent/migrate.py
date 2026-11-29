"""Bir martalik ko'chirish: avvalgi bitta kanalli sozlamani (TELEGRAM_CHANNEL_ID, brand.md, qadalgan sozlamalar,
data/history.jsonl) bazadagi birinchi mijozga aylantiradi. Mijoz allaqachon bo'lsa, hech narsa qilmaydi.
"""
import json
import logging
from datetime import datetime

import requests

from . import config, schedule
from .db import DB, UTC
from .telegram_api import TelegramError

log = logging.getLogger("smm-agent")
LEGACY_MARKER = "⚙️ Panel sozlamalari"
FOREVER = datetime(2100, 1, 1, tzinfo=UTC)  # platforma egasining o'z kanali: bepul


def _legacy_settings(tg, admin_id: int) -> dict:
    try:
        pm = tg.call("getChat", chat_id=admin_id).get("pinned_message") or {}
    except TelegramError:
        return {}
    text = pm.get("text") or ""
    if (pm.get("from") or {}).get("is_bot") and text.startswith(LEGACY_MARKER) and "\n" in text:
        try:
            return schedule.clean(json.loads(text.split("\n", 1)[1]))
        except ValueError:
            pass
    return {}


def _legacy_history() -> list[dict]:
    text = ""
    url = config.history_url()
    if url:
        try:
            resp = requests.get(url, timeout=10)
            text = resp.text if resp.status_code == 200 else ""
        except requests.RequestException:
            text = ""
    if not text and config.HISTORY_FILE.exists():
        text = config.HISTORY_FILE.read_text(encoding="utf-8")
    out = []
    for line in text.splitlines():
        try:
            item = json.loads(line)
        except ValueError:
            continue
        if isinstance(item, dict) and item.get("mids"):
            out.append(item)
    return out


def bootstrap(tg, db: DB, admin_id: int) -> int | None:
    """Ko'chirilgan mijoz raqamini qaytaradi (yoki None)."""
    channel = config._env("TELEGRAM_CHANNEL_ID")
    if not channel:
        return None
    try:
        chat = tg.call("getChat", chat_id=channel)
    except TelegramError:
        log.exception("Eski kanal topilmadi, ko'chirish o'tkazib yuborildi")
        return None
    if db.tenant_by_channel(chat["id"]):
        return None
    t, _ = db.link_channel(chat["id"], admin_id, "", chat.get("username") or "", chat.get("title") or "",
                           group_id=chat.get("linked_chat_id"))
    brand = {"raw": config.brand()} if config.BRAND_FILE.exists() else {}
    db.update_tenant(t.id, brand=brand, settings=_legacy_settings(tg, admin_id), paid_until=FOREVER)
    history = _legacy_history()
    for entry in history:
        db.import_post(t.id, entry)
    log.info("Eski kanal #%s mijoz sifatida ko'chirildi (%d ta post)", t.id, len(history))
    return t.id
