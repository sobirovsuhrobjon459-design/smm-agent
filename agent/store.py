"""Doimiy ma'lumotlar: panel sozlamalari, izohlarga javoblar jurnali va post tarixi.

DATABASE_URL (masalan, Neon Postgres) berilsa, hammasi bazada saqlanadi va server uxlab qolsa ham yo'qolmaydi.
Berilmasa, xotirada saqlanadi (server qayta ishga tushganda tozalanadi).
"""
import logging
import threading
from datetime import datetime, timezone

from . import config

log = logging.getLogger("smm-agent")
KEEP = 500  # xotirada saqlanadigan yozuvlar soni


def defaults() -> dict:
    return {"auto_posts": True, "replies": True, "reply_limit": config.reply_daily_limit(), "plan": config.auto_plan()}


def clean(changes: dict) -> dict:
    """Paneldan kelgan sozlamalarni tekshiradi; noto'g'ri qiymatlar tashlab yuboriladi."""
    out = {}
    for key in ("auto_posts", "replies"):
        if isinstance(changes.get(key), bool):
            out[key] = changes[key]
    try:
        if "reply_limit" in changes:
            out["reply_limit"] = max(0, min(5000, int(changes["reply_limit"])))
    except (TypeError, ValueError):
        pass
    plan = changes.get("plan")
    if isinstance(plan, list):
        plan = [p for p in plan if p in config.KINDS][:8]
        if plan:
            out["plan"] = plan
    return out


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _counts(statuses: list[str]) -> dict:
    out = {"total": len(statuses), "replied": 0, "silent": 0, "escalated": 0, "error": 0}
    for s in statuses:
        out[s] = out.get(s, 0) + 1
    return out


class MemoryStore:
    persistent = False
    error = None

    def __init__(self):
        self._settings: dict = {}
        self._replies: list[dict] = []
        self._posts: list[dict] = []
        self._lock = threading.Lock()

    def settings(self) -> dict:
        with self._lock:
            return {**defaults(), **self._settings}

    def update_settings(self, changes: dict) -> dict:
        with self._lock:
            self._settings.update(clean(changes))
        return self.settings()

    def log_reply(self, item: dict) -> None:
        with self._lock:
            self._replies.append({"at": _now(), "day": item.get("day") or history_day(), **item})
            del self._replies[:-KEEP]

    def replies(self, limit: int = 50) -> list[dict]:
        with self._lock:
            return list(reversed(self._replies[-limit:]))

    def replies_today(self) -> dict:
        day = history_day()
        with self._lock:
            return _counts([r.get("status", "") for r in self._replies if r.get("day") == day])

    def add_post(self, entry: dict) -> None:
        with self._lock:
            self._posts.append(entry)
            del self._posts[:-KEEP]

    def posts(self) -> list[dict]:
        with self._lock:
            return list(self._posts)


class PgStore:
    persistent = True
    error = None
    SCHEMA = """
        create table if not exists smm_settings (key text primary key, value jsonb not null);
        create table if not exists smm_replies (id bigserial primary key, at timestamptz not null default now(),
                                                day text not null, data jsonb not null);
        create index if not exists smm_replies_day on smm_replies (day);
        create table if not exists smm_posts (id bigserial primary key, data jsonb not null);
    """

    def __init__(self, url: str):
        import psycopg
        from psycopg.types.json import Jsonb
        self._psycopg, self._json, self._url = psycopg, Jsonb, url
        with self._conn() as c:
            c.execute(self.SCHEMA)

    def _conn(self):
        return self._psycopg.connect(self._url, autocommit=True, connect_timeout=10)

    def settings(self) -> dict:
        with self._conn() as c:
            rows = c.execute("select key, value from smm_settings").fetchall()
        return {**defaults(), **clean(dict(rows))}

    def update_settings(self, changes: dict) -> dict:
        with self._conn() as c:
            for key, value in clean(changes).items():
                c.execute("insert into smm_settings (key, value) values (%s, %s) "
                          "on conflict (key) do update set value = excluded.value", (key, self._json(value)))
        return self.settings()

    def log_reply(self, item: dict) -> None:
        day = item.get("day") or history_day()
        with self._conn() as c:
            c.execute("insert into smm_replies (day, data) values (%s, %s)", (day, self._json({**item, "day": day})))

    def replies(self, limit: int = 50) -> list[dict]:
        with self._conn() as c:
            rows = c.execute("select at, data from smm_replies order by id desc limit %s", (limit,)).fetchall()
        return [{**data, "at": at.isoformat(timespec="seconds")} for at, data in rows]

    def replies_today(self) -> dict:
        with self._conn() as c:
            rows = c.execute("select coalesce(data->>'status', '') from smm_replies where day = %s",
                             (history_day(),)).fetchall()
        return _counts([r[0] for r in rows])

    def add_post(self, entry: dict) -> None:
        with self._conn() as c:
            c.execute("insert into smm_posts (data) values (%s)", (self._json(entry),))

    def posts(self) -> list[dict]:
        with self._conn() as c:
            rows = c.execute("select data from smm_posts order by id desc limit %s", (KEEP,)).fetchall()
        return [r[0] for r in reversed(rows)]


def history_day() -> str:
    return datetime.now(config.TZ).strftime("%Y-%m-%d")


_store = None
_store_lock = threading.Lock()


def get() -> "MemoryStore | PgStore":
    global _store
    with _store_lock:
        if _store is None:
            url = config.database_url()
            if url:
                try:
                    _store = PgStore(url)
                except Exception as e:
                    log.exception("Bazaga ulanib bo'lmadi, ma'lumotlar xotirada saqlanadi")
                    _store = MemoryStore()
                    _store.error = str(e).splitlines()[0][:200] if str(e) else type(e).__name__
            else:
                _store = MemoryStore()
        return _store


def reset(new=None) -> None:
    """Testlar uchun: omborni almashtiradi."""
    global _store
    with _store_lock:
        _store = new
