"""GitHub Actions kuniga 4 marta ishga tushiradi: kanalga bitta post yoki test chiqaradi (tasdiqlashsiz).

Qaysi tur chiqishi AUTO_PLAN bo'yicha tanlanadi (standart: post, test, post, test).
POST_KIND=post yoki test bo'lsa, shu tur majburan chiqadi (qo'lda ishga tushirish uchun).
"""
import logging
import os

from . import config, history
from .bot import make_bot


def choose(plan: list[str], done_today: int) -> str:
    return plan[done_today % len(plan)] if plan else "post"


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    bot = make_bot()
    kind = os.environ.get("POST_KIND", "").strip().lower()
    if kind not in config.KINDS:
        kind = choose(config.auto_plan(), history.auto_count_today())
    try:
        done = bot.auto_post(kind)
    except Exception as e:
        logging.exception("Avtomatik post chiqmadi")
        bot.notify(f"⚠️ Avtomatik post kanalga chiqmadi: {str(e)[:300]}")
        raise SystemExit(1)
    logging.info("Kanalga chiqdi: %s", done)


if __name__ == "__main__":
    main()
