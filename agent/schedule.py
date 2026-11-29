"""Navbat: tasdiqlangan postlar belgilangan vaqtda kanalga chiqadi (data/queue.json)."""
import json
import secrets
from datetime import datetime, time, timedelta

from . import config

MONTHS = ["yanvar", "fevral", "mart", "aprel", "may", "iyun", "iyul", "avgust",
          "sentabr", "oktabr", "noyabr", "dekabr"]


def load() -> list[dict]:
    path = config.QUEUE_FILE
    if not path.exists():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8") or "[]")
        return data if isinstance(data, list) else []
    except ValueError:
        return []


def save(items: list[dict]) -> None:
    path = config.QUEUE_FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    items = sorted(items, key=lambda i: i["due"])
    path.write_text(json.dumps(items, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")


def now() -> datetime:
    return datetime.now(config.TZ)


def next_slot(current: datetime, times: list[time], taken: set[str]) -> datetime:
    """Bo'sh bo'lgan eng yaqin vaqt (kamida 3 daqiqadan keyin)."""
    current = current.astimezone(config.TZ)
    for day in range(60):
        d = (current + timedelta(days=day)).date()
        for t in times:
            slot = datetime.combine(d, t, tzinfo=config.TZ)
            if slot > current + timedelta(minutes=3) and slot.isoformat() not in taken:
                return slot
    return current + timedelta(minutes=5)


def add(parts: list[dict], admin_chat: int, admin_mid: int, preview: str, current: datetime | None = None) -> dict:
    items = load()
    due = next_slot(current or now(), config.publish_times(), {i["due"] for i in items})
    item = {"id": secrets.token_hex(3), "due": due.isoformat(), "parts": parts,
            "admin_chat": admin_chat, "admin_mid": admin_mid, "preview": preview[:200]}
    items.append(item)
    save(items)
    return item


def find(admin_chat, admin_mid) -> dict | None:
    """Shu qoralama navbatda turgan bo'lsa, uni qaytaradi."""
    return next((i for i in load() if i["admin_chat"] == admin_chat and i["admin_mid"] == admin_mid), None)


def remove(item_id: str) -> dict | None:
    items = load()
    found = next((i for i in items if i["id"] == item_id), None)
    if found:
        save([i for i in items if i["id"] != item_id])
    return found


def pop_due(current: datetime | None = None) -> list[dict]:
    """Vaqti kelganlarni navbatdan oladi. Avval faylga yoziladi: ish o'rtada uzilsa ham post ikki marta chiqmaydi."""
    current = current or now()
    items = load()
    due = [i for i in items if datetime.fromisoformat(i["due"]) <= current]
    if due:
        save([i for i in items if i not in due])
    return due


def fmt(due_iso: str) -> str:
    d = datetime.fromisoformat(due_iso).astimezone(config.TZ)
    return f"{d.day}-{MONTHS[d.month - 1]}, {d:%H:%M}"
