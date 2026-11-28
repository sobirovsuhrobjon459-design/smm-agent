"""Har kuni ishga tushadi: adminga qoralama post(lar) yuboradi."""
import logging

from . import config
from .bot import make_bot


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    bot = make_bot()
    n = config.posts_per_day()
    for i in range(n):
        bot.send_draft()
        logging.info("Qoralama %d/%d yuborildi", i + 1, n)


if __name__ == "__main__":
    main()
