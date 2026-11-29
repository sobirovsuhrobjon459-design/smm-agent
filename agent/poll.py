"""Har ~5 daqiqada ishga tushadi: tugma bosishlar va xabarlarni qayta ishlaydi, navbatdagi postlarni chiqaradi.

Server kerak emas: Telegram yangi xabarlarni 24 soatgacha saqlaydi, biz ularni olib,
qayta ishlab, "o'qildi" deb belgilaymiz.
"""
import logging

from .bot import make_bot
from .telegram_api import TelegramError


def _warn(bot, text: str) -> None:
    try:
        bot.tg.call("sendMessage", chat_id=bot.admin, text=text)
    except TelegramError:
        pass


def run(bot) -> int:
    updates = bot.tg.call("getUpdates", timeout=0, allowed_updates=["message", "callback_query"])
    for upd in updates:
        # Avval "o'qildi" deb belgilaymiz: ishga tushish o'rtada uzilsa ham post ikki marta chiqmaydi.
        bot.tg.call("getUpdates", offset=upd["update_id"] + 1, limit=1, timeout=0)
        try:
            bot.handle(upd)
        except Exception as e:  # bitta xato butun navbatni to'xtatmasin
            logging.exception("Update %s qayta ishlanmadi", upd.get("update_id"))
            _warn(bot, f"⚠️ Xatolik: {str(e)[:300]}")
    try:
        published = bot.publish_due()
        if published:
            logging.info("Navbatdan %d ta post chiqdi", published)
    except Exception as e:
        logging.exception("Navbatni qayta ishlashda xato")
        _warn(bot, f"⚠️ Navbat xatosi: {str(e)[:300]}")
    return len(updates)


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    n = run(make_bot())
    logging.info("%d ta update qayta ishlandi", n)


if __name__ == "__main__":
    main()
