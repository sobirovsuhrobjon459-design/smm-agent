"""Bot mantiqi: qoralama yuborish va admin harakatlarini qayta ishlash."""
import logging

from . import config, history, writer
from .telegram_api import Telegram, TelegramError

log = logging.getLogger("smm-agent")

DRAFT_KEYBOARD = {
    "inline_keyboard": [[
        {"text": "✅ Joylash", "callback_data": "ok"},
        {"text": "🔄 Boshqa variant", "callback_data": "redo"},
        {"text": "❌ O'chirish", "callback_data": "no"},
    ]]
}
DONE_KEYBOARD = {"inline_keyboard": [[{"text": "✅ Kanalga joylandi", "callback_data": "noop"}]]}

HELP = """<b>SMM agent</b> 🤖

Har kuni sizga qoralama post yuboraman. Tugmalar:
✅ Joylash: postni kanalga chiqaradi
🔄 Boshqa variant: shu mavzuda yangidan yozadi
❌ O'chirish: qoralamani o'chiradi

<b>Buyruqlar:</b>
• Istalgan matn yozing: shu mavzuda qoralama tayyorlayman
• Qoralamaga <i>reply</i> qilib ko'rsatma yozing (masalan: "qisqaroq qil", "hazil qo'sh"): o'shanday qayta yozaman
• /reja: 7 kunlik kontent reja
• /post: o'zim mavzu tanlab qoralama yozaman

Bot har ~30 daqiqada javob beradi (GitHub Actions jadvali bo'yicha)."""


class Bot:
    def __init__(self, tg: Telegram, admin_id: int, channel_id: str, ai=None):
        self.tg = tg
        self.admin = admin_id
        self.channel = channel_id
        self.ai = ai  # testlar uchun soxta Claude mijozi

    # --- qoralamalar ---
    def send_draft(self, topic: str | None = None):
        text = writer.write_post(topic=topic, recent=history.recent(), client=self.ai)
        return self.tg.send_html(self.admin, text, reply_markup=DRAFT_KEYBOARD)

    # --- update'larni qayta ishlash ---
    def handle(self, update: dict) -> None:
        if "callback_query" in update:
            self._on_button(update["callback_query"])
        elif "message" in update:
            self._on_message(update["message"])

    def _on_button(self, cq: dict) -> None:
        if cq.get("from", {}).get("id") != self.admin:
            return
        msg = cq.get("message") or {}
        chat_id = msg.get("chat", {}).get("id")
        mid = msg.get("message_id")
        action = cq.get("data")
        note = None

        if action == "ok":
            # Formatlash (qalin, kursiv, havolalar) entities orqali aynan ko'chiriladi.
            self.tg.call("sendMessage", chat_id=self.channel, text=msg["text"],
                         entities=msg.get("entities"), link_preview_options={"is_disabled": True})
            history.add(msg["text"])
            self.tg.call("editMessageReplyMarkup", chat_id=chat_id, message_id=mid, reply_markup=DONE_KEYBOARD)
            note = "Kanalga joylandi ✅"
        elif action == "redo":
            new = writer.rewrite(msg.get("text", ""), client=self.ai)
            self.tg.edit_html(chat_id, mid, new, reply_markup=DRAFT_KEYBOARD)
            note = "Yangi variant tayyor"
        elif action == "no":
            try:
                self.tg.call("deleteMessage", chat_id=chat_id, message_id=mid)
            except TelegramError:
                self.tg.call("editMessageReplyMarkup", chat_id=chat_id, message_id=mid,
                             reply_markup={"inline_keyboard": [[{"text": "❌ Bekor qilindi", "callback_data": "noop"}]]})

        try:
            self.tg.call("answerCallbackQuery", callback_query_id=cq["id"], text=note)
        except TelegramError:
            pass  # 15 daqiqadan eski tugma bosishlariga javob berib bo'lmaydi, bu normal

    def _on_message(self, msg: dict) -> None:
        if msg.get("from", {}).get("id") != self.admin or msg.get("chat", {}).get("type") != "private":
            return
        text = (msg.get("text") or "").strip()
        if not text:
            return
        cmd = text.split()[0].split("@")[0].lower()

        if cmd in ("/start", "/help", "/yordam"):
            self.tg.send_html(self.admin, HELP)
            return
        if cmd == "/reja":
            plan = writer.content_plan(recent=history.recent(), client=self.ai)
            self.tg.send_html(self.admin, plan)
            return

        reply = msg.get("reply_to_message")
        if reply and reply.get("from", {}).get("is_bot") and reply.get("text"):
            new = writer.rewrite(reply["text"], instruction=text, client=self.ai)
            self.tg.send_html(self.admin, new, reply_markup=DRAFT_KEYBOARD)
            return

        topic = text[len(cmd):].strip() if cmd == "/post" else text
        self.send_draft(topic or None)


def make_bot() -> Bot:
    return Bot(Telegram(config.telegram_token()), config.admin_id(), config.channel_id())
