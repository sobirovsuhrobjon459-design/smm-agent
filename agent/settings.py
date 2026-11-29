"""Panel sozlamalari: post jadvali, izohlarga javob, kunlik chegara.

Sozlamalar bot chatidagi qadalgan (pin) xabarda JSON ko'rinishida saqlanadi. Shuning uchun baza kerak emas:
server uxlab qolsa ham yo'qolmaydi va GitHub Actions ham ularni bot tokeni bilan o'qiy oladi.
"""
import json
import logging
import re
import threading
import time

from . import config
from .telegram_api import Telegram, TelegramError

log = logging.getLogger("smm-agent")
MARKER = "⚙️ Panel sozlamalari"
MAX_SLOTS = 8
TIME_RE = re.compile(r"^([01]?\d|2[0-3]):([0-5]\d)$")


def default_schedule() -> list[dict]:
    plan = config.auto_plan()
    return [{"time": f"{h:02d}:{m:02d}", "kind": plan[i % len(plan)]} for i, (h, m) in enumerate(config.AUTO_TIMES)]


def defaults() -> dict:
    return {"auto_posts": True, "replies": True, "reply_limit": config.reply_daily_limit(),
            "schedule": default_schedule()}


def clean(changes: dict) -> dict:
    """Kelgan sozlamalarni tekshiradi; noto'g'ri qiymatlar tashlab yuboriladi."""
    out = {}
    if not isinstance(changes, dict):
        return out
    for key in ("auto_posts", "replies"):
        if isinstance(changes.get(key), bool):
            out[key] = changes[key]
    try:
        if "reply_limit" in changes and not isinstance(changes["reply_limit"], bool):
            out["reply_limit"] = max(0, min(5000, int(changes["reply_limit"])))
    except (TypeError, ValueError):
        pass
    sched = changes.get("schedule")
    if isinstance(sched, list):
        slots = {}
        for s in sched:
            if not isinstance(s, dict) or s.get("kind") not in config.KINDS:
                continue
            m = TIME_RE.match(str(s.get("time", "")).strip())
            if m:
                slots[f"{int(m[1]):02d}:{m[2]}"] = s["kind"]
        out["schedule"] = [{"time": t, "kind": k} for t, k in sorted(slots.items())][:MAX_SLOTS]
    return out


class Settings:
    """Sozlamalarni qadalgan xabardan o'qiydi (kesh bilan) va o'sha xabarni tahrirlab saqlaydi."""

    def __init__(self, tg=None, admin_id: int | None = None, ttl: float = 300, clock=time.monotonic):
        self.tg, self.admin, self.ttl, self.clock = tg, admin_id, ttl, clock
        self._data: dict = {}
        self._at = None
        self._pinned_id = None
        self._lock = threading.Lock()

    def get(self) -> dict:
        with self._lock:
            if self.tg and (self._at is None or self.clock() - self._at > self.ttl):
                self._load()
            return {**defaults(), **self._data}

    def update(self, changes: dict) -> dict:
        with self._lock:
            if self.tg and self._at is None:
                self._load()
                if self._at is None:  # o'qib bo'lmadi: eski sozlamalar ustidan yozib yubormaylik
                    raise RuntimeError("Telegram'dan sozlamalarni o'qib bo'lmadi, birozdan keyin qayta urinib ko'ring")
            self._data = {**self._data, **clean(changes)}
            if self.tg:
                self._save()
            return {**defaults(), **self._data}

    def _load(self) -> None:
        try:
            chat = self.tg.call("getChat", chat_id=self.admin)
        except Exception:
            log.exception("Sozlamalar o'qilmadi, avvalgisi ishlatiladi")
            return  # keyingi so'rovda yana urinib ko'riladi
        self._at = self.clock()
        pm = chat.get("pinned_message") or {}
        text = pm.get("text") or ""
        if (pm.get("from") or {}).get("is_bot") and text.startswith(MARKER) and "\n" in text:
            try:
                self._data = clean(json.loads(text.split("\n", 1)[1]))
                self._pinned_id = pm.get("message_id")
            except ValueError:
                log.warning("Qadalgan sozlamalar xabari buzilgan, standart sozlamalar ishlatiladi")

    def _save(self) -> None:
        text = MARKER + " (o'chirmang va pindan olmang: panel shu yerdan o'qiydi)\n" + \
            json.dumps(self._data, ensure_ascii=False)
        if self._pinned_id:
            try:
                self.tg.call("editMessageText", chat_id=self.admin, message_id=self._pinned_id, text=text)
                return
            except TelegramError as e:
                if "not modified" in str(e):
                    return
                log.warning("Sozlamalar xabari tahrirlanmadi (%s), yangisi yuboriladi", e)
        msg = self.tg.call("sendMessage", chat_id=self.admin, text=text, disable_notification=True)
        self.tg.call("pinChatMessage", chat_id=self.admin, message_id=msg["message_id"], disable_notification=True)
        self._pinned_id = msg["message_id"]


_instance = None
_instance_lock = threading.Lock()


def get() -> Settings:
    global _instance
    with _instance_lock:
        if _instance is None:
            token = config._env("TELEGRAM_BOT_TOKEN")
            admin = config._env("TELEGRAM_ADMIN_ID")
            if token and admin.lstrip("-").isdigit():
                _instance = Settings(Telegram(token), int(admin))
            else:
                _instance = Settings()
        return _instance


def reset(new=None) -> None:
    """Testlar uchun."""
    global _instance
    with _instance_lock:
        _instance = new
