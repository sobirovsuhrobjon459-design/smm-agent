"""GitHub Actions har 15 daqiqada ishga tushiradi: paneldagi jadval bo'yicha vaqti kelgan postni chiqaradi.

Jadval (vaqt + tur) panelda o'zgartiriladi va bot chatidagi qadalgan xabarda saqlanadi (settings.py).
  python -m agent.autopost --check   vaqti kelgan post bormi, tekshiradi (og'ir kutubxonalarsiz, GITHUB_OUTPUT'ga yozadi)
  python -m agent.autopost           POST_KIND (post/test) berilsa shu turni, aks holda jadval bo'yicha chiqaradi
"""
import logging
import os
import sys
from datetime import datetime, timedelta

from . import config, history, settings

GRACE = timedelta(minutes=90)  # GitHub kechiksa ham shu oraliqda post baribir chiqadi


def due_slot(schedule: list[dict], now: datetime, done: set[str]) -> dict | None:
    """Vaqti kelgan (90 daqiqadan ko'p kechikmagan) va bugun hali chiqmagan eng erta jadval qatori."""
    now = now.astimezone(config.TZ)
    for slot in sorted(schedule, key=lambda s: s["time"]):
        h, m = map(int, slot["time"].split(":"))
        at = now.replace(hour=h, minute=m, second=0, microsecond=0)
        if at <= now <= at + GRACE and slot["time"] not in done:
            return slot
    return None


def find_due(now: datetime | None = None) -> dict | None:
    cfg = settings.get().get()
    if not cfg["auto_posts"]:
        logging.info("Avtomatik postlar panelda o'chirilgan")
        return None
    return due_slot(cfg["schedule"], now or datetime.now(config.TZ), history.slots_done_today())


def check() -> None:
    slot = find_due()
    logging.info("Vaqti kelgan post: %s", slot or "yo'q")
    out = os.environ.get("GITHUB_OUTPUT")
    if out and slot:
        with open(out, "a", encoding="utf-8") as f:
            f.write(f"kind={slot['kind']}\nslot={slot['time']}\n")


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    if "--check" in sys.argv[1:]:
        return check()
    kind = os.environ.get("POST_KIND", "").strip().lower()
    slot = os.environ.get("POST_SLOT", "").strip() or None
    if kind not in config.KINDS:
        found = find_due()
        if not found:
            return
        kind, slot = found["kind"], found["time"]

    from .bot import make_bot  # og'ir kutubxonalar (matplotlib) faqat post chiqarishda kerak
    bot = make_bot()
    try:
        done = bot.auto_post(kind, slot=slot)
    except Exception as e:
        logging.exception("Avtomatik post chiqmadi")
        bot.notify(f"⚠️ Avtomatik post kanalga chiqmadi: {str(e)[:300]}")
        raise SystemExit(1)
    logging.info("Kanalga chiqdi: %s (%s)", done, slot or "qo'lda")


if __name__ == "__main__":
    main()
