"""Telegram Mini App: admin uchun boshqaruv paneli (statistika, postlar, izohlar jurnali, sozlamalar).

Panel faqat Telegram ichida ochiladi. Har bir so'rovda Telegram imzolagan initData tekshiriladi:
imzo bot tokeni bilan to'g'ri bo'lishi va foydalanuvchi TELEGRAM_ADMIN_ID bo'lishi shart.
"""
import hashlib
import hmac
import json
import time
from datetime import datetime, timedelta
from pathlib import Path
from urllib.parse import parse_qsl

from . import config, history, settings, store

STATIC = Path(__file__).resolve().parent / "static"
MAX_AGE = 24 * 3600  # initData shu muddatdan eski bo'lsa, qabul qilinmaydi


def verify_init_data(init_data: str, token: str, now=time.time) -> dict | None:
    """Telegram imzosini tekshiradi va foydalanuvchini qaytaradi (yoki None)."""
    try:
        pairs = dict(parse_qsl(init_data or "", keep_blank_values=True, strict_parsing=True))
    except ValueError:
        return None
    received = pairs.pop("hash", "")
    if not received:
        return None
    check = "\n".join(f"{k}={v}" for k, v in sorted(pairs.items()))
    secret = hmac.new(b"WebAppData", token.encode(), hashlib.sha256).digest()
    expected = hmac.new(secret, check.encode(), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected, received):
        return None
    try:
        if now() - int(pairs.get("auth_date", "0")) > MAX_AGE:
            return None
        user = json.loads(pairs.get("user", "{}"))
    except ValueError:
        return None
    return user if isinstance(user, dict) else None


def next_post_time(schedule: list[dict], now: datetime | None = None) -> str | None:
    now = (now or datetime.now(config.TZ)).astimezone(config.TZ)
    times = sorted(s["time"] for s in schedule)
    for day in (0, 1):
        for t in times:
            h, m = map(int, t.split(":"))
            slot = (now + timedelta(days=day)).replace(hour=h, minute=m, second=0, microsecond=0)
            if slot > now:
                return ("bugun " if day == 0 else "ertaga ") + t
    return None


def _post_view(e: dict) -> dict:
    mids = e.get("mids") or []
    return {"date": e.get("date"), "kind": e.get("kind") or "post", "auto": bool(e.get("auto")),
            "preview": e.get("preview", ""), "link": config.channel_link(mids[0]) if mids else ""}


class Panel:
    def __init__(self, bot, jobs, db=None, cfg=None):
        self.bot = bot
        self.jobs = jobs  # admin ishlari bajariladigan oqim (post yozish bir necha soniya oladi)
        self.db = db or store.get()
        self.cfg = cfg or settings.get()

    def summary(self) -> dict:
        cfg = self.cfg.get()
        posts = history.entries()
        today = history.today()
        db_error = self.db.error
        try:
            replies, counts = self.db.replies(50), self.db.replies_today()
        except Exception as e:  # baza o'chgan yoki muddati tugagan bo'lsa ham panel ochilsin
            replies, counts = [], {"total": 0, "replied": 0, "silent": 0, "escalated": 0, "error": 0}
            db_error = "Bazaga ulanib bo'lmadi: " + (str(e).splitlines()[0][:150] if str(e) else type(e).__name__)
        on = cfg["auto_posts"] and cfg["schedule"]
        return {
            "settings": cfg,
            "today": {
                "posts": sum(1 for e in posts if e.get("date") == today and e.get("mids")),
                "posts_planned": len(cfg["schedule"]) if cfg["auto_posts"] else 0,
                "next_post": next_post_time(cfg["schedule"]) if on else None,
                "replies": counts,
            },
            "posts": [_post_view(e) for e in reversed(posts[-30:])],
            "replies": replies,
            "waiting": [r for r in replies if r.get("status") == "escalated" and r.get("day") == today],
            "db": {"persistent": self.db.persistent, "error": db_error},
            "channel": config.channel_link(0).rsplit("/", 1)[0] if config.channel_link(0) else "",
        }

    def update_settings(self, body: dict) -> dict:
        try:
            return {"settings": self.cfg.update(body or {})}
        except RuntimeError as e:
            raise ValueError(str(e))

    def post_now(self, body: dict) -> dict:
        kind = (body or {}).get("kind")
        if kind not in config.KINDS:
            raise ValueError("kind: post yoki test bo'lishi kerak")
        self.jobs.submit(self._run, self.bot.auto_post, kind)
        return {"ok": True, "message": "Tayyorlanyapti: 1–2 daqiqada kanalga chiqadi"}

    def draft(self, body: dict) -> dict:
        topic = " ".join(str((body or {}).get("topic") or "").split())[:300] or None
        self.jobs.submit(self._run, self.bot.send_draft, topic)
        return {"ok": True, "message": "Qoralama bir necha soniyada chatga keladi"}

    def _run(self, fn, arg):
        try:
            fn(arg)
        except Exception as e:
            self.bot.notify(f"⚠️ Paneldan buyruq bajarilmadi: {str(e)[:300]}")

    def handle(self, method: str, path: str, body: dict | None) -> tuple[int, dict]:
        routes = {("GET", "/api/summary"): lambda: self.summary(),
                  ("POST", "/api/settings"): lambda: self.update_settings(body),
                  ("POST", "/api/post"): lambda: self.post_now(body),
                  ("POST", "/api/draft"): lambda: self.draft(body)}
        fn = routes.get((method, path))
        if not fn:
            return 404, {"error": "topilmadi"}
        try:
            return 200, fn()
        except ValueError as e:
            return 400, {"error": str(e)}
