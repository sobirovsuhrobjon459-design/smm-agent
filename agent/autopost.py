"""GitHub Actions kuniga 4 marta ishga tushiradi: kanalga bitta post yoki test chiqaradi (tasdiqlashsiz).

Qaysi tur chiqishi paneldagi reja (yoki AUTO_PLAN) bo'yicha tanlanadi (standart: post, test, post, test).
Panelda avtomatik postlar o'chirilgan bo'lsa, hech narsa chiqmaydi.
POST_KIND=post yoki test bo'lsa, shu tur baribir chiqadi (qo'lda ishga tushirish uchun).
"""
import logging
import os

from . import config, history, store
from .bot import make_bot


def choose(plan: list[str], done_today: int) -> str:
    return plan[done_today % len(plan)] if plan else "post"


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    kind = os.environ.get("POST_KIND", "").strip().lower()
    settings = store.get().settings()  # paneldagi sozlamalar (baza ulangan bo'lsa)
    if kind not in config.KINDS:
        if not settings["auto_posts"]:
            logging.info("Avtomatik postlar panelda o'chirilgan, hech narsa chiqmaydi")
            return
        kind = choose(settings["plan"], history.auto_count_today())
    bot = make_bot()
    try:
        done = bot.auto_post(kind)
    except Exception as e:
        logging.exception("Avtomatik post chiqmadi")
        bot.notify(f"⚠️ Avtomatik post kanalga chiqmadi: {str(e)[:300]}")
        raise SystemExit(1)
    logging.info("Kanalga chiqdi: %s", done)


if __name__ == "__main__":
    main()
