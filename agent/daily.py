"""Har kuni ishga tushadi: adminga qoralama post(lar) va test(lar) yuboradi."""
import logging

from . import config
from .bot import make_bot
from .telegram_api import TelegramError


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    bot = make_bot()
    jobs = [("Post", bot.send_draft)] * config.posts_per_day() + [("Test", bot.send_quiz)] * config.quizzes_per_day()
    failed = 0
    for i, (name, job) in enumerate(jobs, 1):
        try:
            job()
            logging.info("%s qoralamasi yuborildi (%d/%d)", name, i, len(jobs))
        except Exception as e:  # bittasi xato bersa, qolganlari baribir yuborilsin
            failed += 1
            logging.exception("%s qoralamasi yuborilmadi", name)
            try:
                bot.tg.call("sendMessage", chat_id=bot.admin, text=f"⚠️ {name} tayyorlanmadi: {str(e)[:300]}")
            except TelegramError:
                pass
    if jobs and failed == len(jobs):
        raise SystemExit("Birorta ham qoralama yuborilmadi")


if __name__ == "__main__":
    main()
