"""Kanalga chiqqan postlar tarixi (takrorlanmaslik uchun)."""
import json
from datetime import datetime, timezone

from . import config


def recent(n: int = 15) -> list[str]:
    path = config.HISTORY_FILE
    if not path.exists():
        return []
    items = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line:
            try:
                items.append(json.loads(line)["preview"])
            except (ValueError, KeyError):
                continue
    return items[-n:]


def published(key: str) -> bool:
    """Shu qoralama (admin chatidagi xabar) allaqachon kanalga chiqqanmi."""
    path = config.HISTORY_FILE
    if not key or not path.exists():
        return False
    return f'"key": "{key}"' in path.read_text(encoding="utf-8")


def add(text: str, key: str | None = None) -> None:
    path = config.HISTORY_FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    preview = " ".join(text.split())[:200]
    entry = {"date": datetime.now(timezone.utc).strftime("%Y-%m-%d"), "preview": preview}
    if key:
        entry["key"] = key
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")
