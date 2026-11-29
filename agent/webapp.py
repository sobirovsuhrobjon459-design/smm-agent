"""Telegram Mini App: har bir kanal egasi uchun boshqaruv paneli (jadval, brend, izohlar, statistika).

Har bir so'rovda Telegram imzolagan initData tekshiriladi; foydalanuvchi faqat o'z kanalini ko'radi.
"""
import hashlib
import hmac
import json
import time
from pathlib import Path
from urllib.parse import parse_qsl

from . import brand as brandmod, schedule
from .db import DB, Tenant, local_day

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
    return user if isinstance(user, dict) and user.get("id") else None


class Panel:
    def __init__(self, bot, db: DB, jobs):
        self.bot = bot
        self.db = db
        self.jobs = jobs  # og'ir ishlar (post yozish) shu oqimda bajariladi

    def summary(self, t: Tenant | None) -> dict:
        if not t:
            return {"onboarding": True, "channel_link": self.bot.channel_link() if self.bot.username else ""}
        cfg = schedule.effective(t.settings)
        db_error = None
        try:
            replies, counts = self.db.replies(t.id, 50), self.db.replies_today(t.id)
        except Exception as e:
            replies, counts = [], {"total": 0, "replied": 0, "silent": 0, "escalated": 0, "error": 0}
            db_error = "Bazaga ulanib bo'lmadi: " + (str(e).splitlines()[0][:150] if str(e) else type(e).__name__)
        on = cfg["auto_posts"] and cfg["schedule"]
        posts = self.db.posts(t.id, 30)
        today = local_day()
        return {
            "tenant": {"id": t.id, "title": t.channel_title, "ref": t.channel_ref, "status": t.status,
                       "until": schedule.fmt_date(t.active_until) if t.active_until else None,
                       "group": bool(t.group_id)},
            "brand": t.brand or {},
            "settings": cfg,
            "today": {
                "posts": self.db.posts_today(t.id),
                "posts_planned": len(cfg["schedule"]) if cfg["auto_posts"] else 0,
                "next_post": schedule.next_post_time(cfg["schedule"]) if on else None,
                "replies": counts,
            },
            "posts": [{"date": p.day, "kind": p.kind, "auto": p.auto, "preview": p.preview,
                       "link": t.link(p.mids[0]) if p.mids else ""} for p in posts],
            "replies": replies,
            "waiting": [r for r in replies if r.get("status") == "escalated" and r.get("day") == today],
            "db": {"persistent": True, "error": db_error},
            "channel": f"https://t.me/{t.channel_username}" if t.channel_username else "",
            "group_link": self.bot.group_link() if self.bot.username else "",
        }

    def update_settings(self, t: Tenant, body: dict) -> dict:
        t = self.db.merge_json(t.id, "settings", schedule.clean(body or {}))
        return {"settings": schedule.effective(t.settings)}

    def save_brand(self, t: Tenant, body: dict) -> dict:
        data = brandmod.clean(body or {})
        if t.brand.get("raw") and not data.get("raw"):
            data["raw"] = t.brand["raw"]  # eski matnli brend saqlanib qoladi
        if not brandmod.is_complete(data):
            raise ValueError("Kamida fan va auditoriyani kiriting")
        first = t.status == "setup"
        t = self.db.save_brand(t.id, data)
        if first:
            self.bot.notify(t.owner_id, f"🎉 Tayyor! Bepul sinov {schedule.fmt_date(t.active_until)}gacha. "
                                        "Postlar jadval bo'yicha chiqadi: jadvalni panel → Sozlamalar'da o'zgartirasiz.")
        return {"brand": t.brand, "status": t.status, "until": schedule.fmt_date(t.active_until)}

    def post_now(self, t: Tenant, body: dict) -> dict:
        kind = (body or {}).get("kind")
        if kind not in schedule.KINDS:
            raise ValueError("kind: post yoki test bo'lishi kerak")
        self._require_active(t)
        self.jobs.submit(self._run, t, self.bot.auto_post, t, kind)
        return {"ok": True, "message": "Tayyorlanyapti: 1–2 daqiqada kanalga chiqadi"}

    def draft(self, t: Tenant, body: dict) -> dict:
        self._require_active(t)
        topic = " ".join(str((body or {}).get("topic") or "").split())[:300] or None
        self.jobs.submit(self._run, t, self.bot.send_draft, t, topic)
        return {"ok": True, "message": "Qoralama bir necha soniyada chatga keladi"}

    @staticmethod
    def _require_active(t: Tenant) -> None:
        if not t.is_active():
            raise ValueError("Obuna faol emas" if t.brand else "Avval brend anketasini to'ldiring")

    def _run(self, t: Tenant, fn, *args):
        try:
            fn(*args)
        except Exception as e:
            self.bot.notify(t.owner_id, f"⚠️ Paneldan buyruq bajarilmadi: {str(e)[:300]}")

    def handle(self, user_id: int, method: str, path: str, body: dict | None) -> tuple[int, dict]:
        t = self.db.tenant_by_owner(user_id)
        if (method, path) == ("GET", "/api/summary"):
            return 200, self.summary(t)
        routes = {("POST", "/api/settings"): self.update_settings, ("POST", "/api/brand"): self.save_brand,
                  ("POST", "/api/post"): self.post_now, ("POST", "/api/draft"): self.draft}
        fn = routes.get((method, path))
        if not fn:
            return 404, {"error": "topilmadi"}
        if not t:
            return 400, {"error": "Avval botni kanalingizga qo'shing"}
        try:
            return 200, fn(t, body)
        except ValueError as e:
            return 400, {"error": str(e)}
