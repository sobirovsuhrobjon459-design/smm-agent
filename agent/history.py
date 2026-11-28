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


def add(text: str) -> None:
    path = config.HISTORY_FILE
    path.parent.mkdir(parents=True, exist_ok=True)
    preview = " ".join(text.split())[:200]
    entry = {"date": datetime.now(timezone.utc).strftime("%Y-%m-%d"), "preview": preview}
    with path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")
