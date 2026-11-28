"""Sozlamalarni tekshiradi va natijani adminga Telegram'da yuboradi."""
import os

from .telegram_api import Telegram, TelegramError

NAMES = ["TELEGRAM_BOT_TOKEN", "TELEGRAM_ADMIN_ID", "TELEGRAM_CHANNEL_ID", "ANTHROPIC_API_KEY"]


def run(env=os.environ, tg_factory=Telegram) -> list[str]:
    lines = []
    present = {n: bool(env.get(n, "").strip()) for n in NAMES}
    for n in NAMES:
        lines.append(f"{'✅' if present[n] else '❌'} {n} {'bor' if present[n] else 'qo‘shilmagan'}")

    if not present["TELEGRAM_BOT_TOKEN"]:
        return lines
    tg = tg_factory(env["TELEGRAM_BOT_TOKEN"].strip())

    try:
        me = tg.call("getMe")
        lines.append(f"✅ Bot tokeni to‘g‘ri: @{me['username']}")
    except TelegramError as e:
        lines.append(f"❌ Bot tokeni noto‘g‘ri ({e}). @BotFather'dan tokenni qayta nusxalang.")
        return lines

    if present["TELEGRAM_CHANNEL_ID"]:
        ch = env["TELEGRAM_CHANNEL_ID"].strip()
        try:
            chat = tg.call("getChat", chat_id=ch)
            member = tg.call("getChatMember", chat_id=ch, user_id=me["id"])
            if member.get("status") == "administrator" and member.get("can_post_messages"):
                lines.append(f"✅ Kanal: «{chat.get('title')}», bot admin, post joylay oladi")
            else:
                lines.append(f"❌ Kanal «{chat.get('title')}» topildi, lekin bot admin emas yoki post joylash huquqi yo‘q")
        except TelegramError as e:
            lines.append(f"❌ Kanal topilmadi ({e}). TELEGRAM_CHANNEL_ID @ bilan yozilganini va bot kanalga qo‘shilganini tekshiring.")

    admin_ok = False
    if present["TELEGRAM_ADMIN_ID"]:
        raw = env["TELEGRAM_ADMIN_ID"].strip()
        if not raw.lstrip("-").isdigit():
            lines.append("❌ TELEGRAM_ADMIN_ID faqat raqam bo‘lishi kerak (@userinfobot bergan Id)")
        else:
            try:
                tg.call("sendMessage", chat_id=int(raw), text="🔎 Tekshiruv natijasi:\n\n" + "\n".join(lines))
                admin_ok = True
            except TelegramError as e:
                lines.append(f"❌ Sizga xabar yuborib bo‘lmadi ({e}). Botga /start yozing va ID to‘g‘riligini tekshiring.")
    if admin_ok:
        lines.append("✅ Natija Telegram'ga yuborildi")
    return lines


def main() -> None:
    for line in run():
        print(line)


if __name__ == "__main__":
    main()
