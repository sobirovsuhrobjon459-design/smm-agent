"""Kanalga chiqqan postlar tarixi (data/history.jsonl).

Ikki vazifasi bor: agent mavzularni takrorlamaydi va izohlarga javob berayotganda post mazmunini
(test savoli, to'g'ri javob, yechim) biladi. Serverda tarix GitHub'dan o'qiladi (HISTORY_URL),
chunki avtomatik postlarni GitHub Actions chiqaradi va tarixni repo'ga yozadi.
"""
import json
import logging
import time
from datetime import datetime

import requests

from . import config, store

REMOTE_TTL = 120  # soniya: GitHub'dagi tarix shuncha vaqt keshda turadi
_remote = {"at": None, "items": []}


def _parse(text: str) -> list[dict]:
    items = []
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            item = json.loads(line)
        except ValueError:
            continue
        if isinstance(item, dict):
            items.append(item)
    return items


def _local() -> list[dict]:
    path = config.HISTORY_FILE
    return _parse(path.read_text(encoding="utf-8")) if path.exists() else []


def _remote_items() -> list[dict]:
    url = config.history_url()
    if not url:
        return []
    now = time.monotonic()
    if _remote["at"] is not None and now - _remote["at"] < REMOTE_TTL:
        return _remote["items"]
    try:
        resp = requests.get(url, timeout=5)
        if resp.status_code == 200:
            _remote["items"] = _parse(resp.text)
    except requests.RequestException:
        pass  # tarmoq xatosi: eski nusxa bilan davom etamiz
    _remote["at"] = now
    return _remote["items"]


def _stored() -> list[dict]:
    st = store.get()
    if not st.persistent:
        return []
    try:
        return st.posts()
    except Exception:
        return []


def entries() -> list[dict]:
    """GitHub, baza va lokal fayldagi yozuvlar (bir xillari bir marta)."""
    seen, out = set(), []
    for e in _remote_items() + _stored() + _local():
        sig = (e.get("date"), e.get("preview"), tuple(e.get("mids") or ()))
        if sig not in seen:
            seen.add(sig)
            out.append(e)
    return out


def today() -> str:
    return datetime.now(config.TZ).strftime("%Y-%m-%d")


def recent(n: int = 15) -> list[str]:
    return [e["preview"] for e in entries() if e.get("preview")][-n:]


def published(key: str) -> bool:
    """Shu qoralama (admin chatidagi xabar) allaqachon kanalga chiqqanmi."""
    return bool(key) and any(e.get("key") == key for e in _local())


def find(channel_mid: int) -> dict | None:
    """Kanaldagi xabar raqami bo'yicha post yozuvini topadi."""
    for e in reversed(entries()):
        if channel_mid in (e.get("mids") or []):
            return e
    return None


def auto_count_today() -> int:
    day = today()
    return sum(1 for e in _local() if e.get("auto") and e.get("date") == day)


def slots_done_today() -> set[str]:
    """Bugun jadval bo'yicha post chiqqan vaqtlar."""
    day = today()
    return {e["slot"] for e in _local() if e.get("slot") and e.get("date") == day}


def add(text: str, key: str | None = None, **extra) -> None:
    path = config.HISTORY_FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    entry = {"date": today(), "preview": " ".join(text.split())[:200]}
    if key:
        entry["key"] = key
    entry.update({k: v for k, v in extra.items() if v is not None})
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")
    st = store.get()
    if st.persistent:
        try:
            st.add_post(entry)
        except Exception:
            logging.getLogger("smm-agent").exception("Post bazaga yozilmadi")
