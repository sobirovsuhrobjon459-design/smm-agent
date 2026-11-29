"""Sozlamalarni tekshiradi va natijani adminga Telegram'da yuboradi (GitHub'da yoki botga /holat yozib)."""
import os

from .telegram_api import Telegram, TelegramError

NAMES = ["TELEGRAM_BOT_TOKEN", "TELEGRAM_ADMIN_ID", "TELEGRAM_CHANNEL_ID", "ANTHROPIC_API_KEY"]


def _channel_lines(tg, me: dict, ch: str) -> list[str]:
    lines = []
    try:
        chat = tg.call("getChat", chat_id=ch)
        member = tg.call("getChatMember", chat_id=ch, user_id=me["id"])
    except TelegramError as e:
        return [f"❌ Kanal topilmadi ({e}). TELEGRAM_CHANNEL_ID @ bilan yozilganini va bot kanalga qo‘shilganini tekshiring."]
    if member.get("status") == "administrator" and member.get("can_post_messages"):
        lines.append(f"✅ Kanal: «{chat.get('title')}», bot admin, post joylay oladi")
    else:
        lines.append(f"❌ Kanal «{chat.get('title')}» topildi, lekin bot admin emas yoki post joylash huquqi yo‘q")

    group = chat.get("linked_chat_id")
    if not group:
        lines.append("❌ Kanalga izohlar guruhi ulanmagan: Kanal → Tahrirlash → Muhokama (Discussion) → guruh tanlang")
        return lines
    try:
        gm = tg.call("getChatMember", chat_id=group, user_id=me["id"])
    except TelegramError:
        gm = {}
    if gm.get("status") == "administrator":
        lines.append("✅ Izohlar guruhi ulangan, bot u yerda admin: izohlarni ko‘radi")
    elif gm.get("status") in ("member", "restricted") and me.get("can_read_all_group_messages"):
        lines.append("✅ Izohlar guruhi ulangan, bot izohlarni ko‘radi")
    elif gm.get("status") in ("member", "restricted"):
        lines.append("❌ Bot izohlar guruhida, lekin admin emas: izohlarni ko‘rishi uchun uni guruhda admin qiling")
    else:
        lines.append("❌ Bot izohlar guruhiga qo‘shilmagan: guruhga qo‘shing va admin qiling")
    return lines


def _webhook_lines(tg) -> list[str]:
    try:
        info = tg.call("getWebhookInfo")
    except TelegramError:
        return []
    if not info.get("url"):
        return ["❌ Server ulanmagan: izohlarga va buyruqlarga javob berilmaydi (README → Render)"]
    lines = ["✅ Server ulangan: izohlarga va buyruqlarga darhol javob beriladi"]
    if info.get("last_error_message"):
        lines.append(f"⚠️ Serverning oxirgi xatosi: {info['last_error_message']}")
    if info.get("pending_update_count", 0) > 5:
        lines.append(f"⚠️ Javob kutayotgan xabarlar: {info['pending_update_count']} ta (server uxlab qolgan bo‘lishi mumkin)")
    return lines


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
        lines += _channel_lines(tg, me, env["TELEGRAM_CHANNEL_ID"].strip())
    lines += _webhook_lines(tg)

    if present["TELEGRAM_ADMIN_ID"]:
        raw = env["TELEGRAM_ADMIN_ID"].strip()
        if not raw.lstrip("-").isdigit():
            lines.append("❌ TELEGRAM_ADMIN_ID faqat raqam bo‘lishi kerak (@userinfobot bergan Id)")
        else:
            try:
                tg.call("sendMessage", chat_id=int(raw), text="🔎 Tekshiruv natijasi:\n\n" + "\n".join(lines))
                lines.append("✅ Natija Telegram'ga yuborildi")
            except TelegramError as e:
                lines.append(f"❌ Sizga xabar yuborib bo‘lmadi ({e}). Botga /start yozing va ID to‘g‘riligini tekshiring.")
    return lines


def main() -> None:
    for line in run():
        print(line)


if __name__ == "__main__":
    main()
