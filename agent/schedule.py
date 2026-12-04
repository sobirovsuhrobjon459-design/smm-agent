"""Mijoz sozlamalari (post jadvali, izohlarga javob, kunlik chegara) va jadval hisob-kitoblari."""
import re
from datetime import datetime, timedelta

from . import config

KINDS = config.KINDS
MAX_SLOTS = 8
GRACE = timedelta(minutes=90)  # server uxlab qolsa ham shu oraliqda post baribir chiqadi
TIME_RE = re.compile(r"^([01]?\d|2[0-3]):([0-5]\d)$")
MONTHS = ["yanvar", "fevral", "mart", "aprel", "may", "iyun", "iyul", "avgust", "sentabr", "oktabr", "noyabr",
          "dekabr"]


def defaults() -> dict:
    return {"auto_posts": True, "replies": True, "reply_limit": 100,
            "schedule": [{"time": "09:00", "kind": "post"}, {"time": "19:00", "kind": "test"}]}


def clean(changes: dict) -> dict:
    """Paneldan kelgan sozlamalarni tekshiradi; noto'g'ri qiymatlar tashlab yuboriladi."""
    out = {}
    if not isinstance(changes, dict):
        return out
    for key in ("auto_posts", "replies"):
        if isinstance(changes.get(key), bool):
            out[key] = changes[key]
    try:
        if "reply_limit" in changes and not isinstance(changes["reply_limit"], bool):
            out["reply_limit"] = max(0, min(1000, int(changes["reply_limit"])))
    except (TypeError, ValueError):
        pass
    if changes.get("card_theme") in config.CARD_THEMES:
        out["card_theme"] = changes["card_theme"]
    sched = changes.get("schedule")
    if isinstance(sched, list):
        slots = {}
        for s in sched:
            if not isinstance(s, dict) or s.get("kind") not in KINDS:
                continue
            m = TIME_RE.match(str(s.get("time", "")).strip())
            if m:
                slots[f"{int(m[1]):02d}:{m[2]}"] = s["kind"]
        out["schedule"] = [{"time": t, "kind": k} for t, k in sorted(slots.items())][:MAX_SLOTS]
    return out


def effective(stored: dict | None) -> dict:
    return {**defaults(), **clean(stored or {})}


def due_slot(schedule: list[dict], now: datetime, taken: set[str]) -> dict | None:
    """Vaqti kelgan (90 daqiqadan ko'p kechikmagan) va bugun hali band qilinmagan eng erta jadval qatori."""
    now = now.astimezone(config.TZ)
    for slot in sorted(schedule, key=lambda s: s["time"]):
        h, m = map(int, slot["time"].split(":"))
        at = now.replace(hour=h, minute=m, second=0, microsecond=0)
        if at <= now <= at + GRACE and slot["time"] not in taken:
            return slot
    return None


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


def day_timeline(schedule: list[dict], posts: dict, now: datetime | None = None) -> list[dict]:
    """Bugungi jadval: har bir vaqt uchun holat. posts: {"07:00": {"status", "preview", "link"}}.

    Holatlar: done (chiqdi), pending (yozilmoqda), failed (chiqmadi), missed (vaqti o'tdi, chiqmadi),
    due (hozir chiqishi kerak), planned (rejada). Birinchi "planned" yoki "due" qator next=True.
    """
    now = (now or datetime.now(config.TZ)).astimezone(config.TZ)
    out, has_next = [], False
    for s in sorted(schedule, key=lambda x: x["time"]):
        h, m = map(int, s["time"].split(":"))
        at = now.replace(hour=h, minute=m, second=0, microsecond=0)
        p = posts.get(s["time"]) or {}
        status = p.get("status")
        if not status:
            if at > now:
                status = "planned"
            elif now <= at + GRACE:
                status = "due"
            else:
                status = "missed"
        row = {"time": s["time"], "kind": s["kind"], "status": status,
               "preview": p.get("preview", ""), "link": p.get("link", ""), "next": False}
        if status in ("planned", "due") and not has_next:
            row["next"], has_next = True, True
            row["minutes"] = max(0, int((at - now).total_seconds() // 60))
        out.append(row)
    return out


def fmt_date(dt: datetime | None) -> str:
    if not dt:
        return "—"
    d = dt.astimezone(config.TZ)
    return f"{d.day}-{MONTHS[d.month - 1]}"
