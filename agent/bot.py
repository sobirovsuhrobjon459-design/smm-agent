"""Bot mantiqi: qoralamalar (matn, rasmli post, test), tasdiqlash, navbat va buyruqlar."""
import html
import logging
import re

from . import config, history, images, schedule, writer
from .telegram_api import CAPTION_LIMIT, Telegram, TelegramError, strip_html, visible_len

log = logging.getLogger("smm-agent")

DRAFT_KEYBOARD = {
    "inline_keyboard": [
        [{"text": "⏰ Navbatga", "callback_data": "q"}, {"text": "⚡ Hozir joylash", "callback_data": "now"}],
        [{"text": "🔄 Boshqa variant", "callback_data": "redo"}, {"text": "❌ O'chirish", "callback_data": "no"}],
    ]
}
DONE_KEYBOARD = {"inline_keyboard": [[{"text": "✅ Kanalga joylandi", "callback_data": "noop"}]]}
POLL_QUESTION = "To'g'ri javobni belgilang 👇"

HELP = """<b>SMM agent</b> 🤖

Har kuni sizga qoralama post va test yuboraman. Tugmalar:
⏰ Navbatga: post belgilangan vaqtda kanalga chiqadi
⚡ Hozir joylash: darhol kanalga chiqaradi
🔄 Boshqa variant: shu mavzuda yangidan yozadi
❌ O'chirish: qoralamani o'chiradi

<b>Buyruqlar:</b>
• Istalgan matn yozing: shu mavzuda post tayyorlayman
• Qoralamaga <i>reply</i> qilib ko'rsatma yozing ("qisqaroq qil", "osonroq misol"): qayta yozaman
• /test [mavzu]: rasmli test savoli + quiz so'rovnoma
• /post [mavzu]: post (kerak bo'lsa formula yoki grafik rasmi bilan)
• /navbat: kanalga chiqishini kutayotgan postlar
• /reja: 7 kunlik kontent reja
• /insta [mavzu]: Instagram uchun rasm + izoh
• /youtube mavzu: Shorts ssenariysi, sarlavha, teglar
• /reklama maqsad: reklama matnlari va auditoriya

Bot har ~5 daqiqada javob beradi (GitHub Actions jadvali bo'yicha)."""


def _clip(text: str, limit: int) -> str:
    text = " ".join((text or "").split())
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def _topic_from_caption(caption: str) -> str | None:
    first = (caption or "").split("\n", 1)[0]
    return first.split("·", 1)[1].strip() if "·" in first else None


class Bot:
    def __init__(self, tg: Telegram, admin_id: int, channel_id: str, ai=None):
        self.tg = tg
        self.admin = admin_id
        self.channel = channel_id
        self.ai = ai  # testlar uchun soxta Claude mijozi

    # --- rasmlar ---
    def _render(self, spec: dict | None) -> bytes | None:
        if not spec or spec.get("kind") in (None, "none"):
            return None
        name, handle = config.card_brand()
        try:
            if spec["kind"] == "formula":
                return images.formula_card(spec.get("title", ""), spec.get("lines") or [], name, handle)
            if spec["kind"] == "graph":
                return images.graph_card(spec.get("title", ""), spec.get("functions") or [],
                                         float(spec.get("x_min", -5)), float(spec.get("x_max", 5)), name, handle)
        except Exception:
            log.exception("Rasm chizilmadi, post rasmsiz yuboriladi")
        return None

    # --- qoralamalar ---
    def send_draft(self, topic: str | None = None):
        post = writer.write_post(topic=topic, recent=history.recent(), client=self.ai)
        return self._send_post(post)

    def _send_post(self, post: dict):
        text = post.get("text", "").strip()
        png = self._render(post.get("image"))
        if png is None:
            return self.tg.send_html(self.admin, text, reply_markup=DRAFT_KEYBOARD)
        if visible_len(text) <= CAPTION_LIMIT:
            return self.tg.send_photo(self.admin, png, caption=text, reply_markup=DRAFT_KEYBOARD)
        # Izoh rasmga sig'masa: avval rasm, keyin unga javob qilib matn (tugmalar matnda).
        photo = self.tg.send_photo(self.admin, png)
        return self.tg.send_html(self.admin, text, reply_markup=DRAFT_KEYBOARD, reply_to=photo["message_id"])

    def _make_quiz(self, topic: str | None) -> tuple[dict, str | None]:
        """Test tuzadi va mustaqil tekshiradi. Ikki urinishda ham mos kelmasa, ogohlantirish qaytaradi."""
        warning = None
        for attempt in range(2):
            quiz = writer.write_quiz(topic=topic, recent=history.recent(), client=self.ai)
            opts, polls = quiz.get("options") or [], quiz.get("poll_options") or []
            if len(opts) != 4 or len(polls) != 4 or not 0 <= int(quiz.get("correct", -1)) <= 3:
                warning = "Test formati noto'g'ri chiqdi"
                continue
            try:
                checked = writer.verify_quiz(quiz, client=self.ai)
            except Exception:
                log.exception("Test tekshiruvi bajarilmadi")
                return quiz, "Avtomatik tekshiruv bajarilmadi, javobni o'zingiz tekshiring."
            if checked == int(quiz["correct"]):
                return quiz, None
            warning = (f"Tekshiruvchi boshqa javob topdi: {'ABCD'[checked] if 0 <= checked <= 3 else '?'} "
                       f"(testda {'ABCD'[int(quiz['correct'])]}). Iltimos, o'zingiz tekshirib ko'ring.")
        if len(quiz.get("options") or []) != 4 or len(quiz.get("poll_options") or []) != 4:
            raise RuntimeError("Claude to'g'ri formatdagi test tuza olmadi, qayta urinib ko'ring")
        return quiz, warning

    def send_quiz(self, topic: str | None = None):
        quiz, warning = self._make_quiz(topic)
        correct = int(quiz["correct"])
        quiz_topic = _clip(quiz.get("topic", ""), 40)
        tag = re.sub(r"[^0-9a-z_]", "", (quiz.get("hashtag") or "").lower())
        caption = (f"🧮 <b>Test</b> · {html.escape(quiz_topic)}\n\n"
                   "✍️ Avval o'zingiz yeching, keyin javobni pastda belgilang.\n\n"
                   + (f"#{tag} " if tag else "") + "#test")
        name, handle = config.card_brand()
        photo_id = None
        try:
            png = images.quiz_card(quiz["question"], quiz["options"], quiz_topic, name, handle)
            photo_id = self.tg.send_photo(self.admin, png, caption=caption)["message_id"]
            question = POLL_QUESTION
        except Exception:
            log.exception("Test rasmi chizilmadi, savol so'rovnoma matniga yoziladi")
            question = _clip(re.sub(r"\$[^$]*\$", lambda m: images._plain_math(m[0]), quiz["question"]), 300)
        poll = self.tg.call(
            "sendPoll", chat_id=self.admin, question=question,
            options=[{"text": _clip(o, 100)} for o in quiz["poll_options"]],
            type="quiz", correct_option_id=correct, explanation=_clip(quiz.get("explanation", ""), 200) or None,
            is_anonymous=True, reply_parameters={"message_id": photo_id} if photo_id else None,
            reply_markup=DRAFT_KEYBOARD)
        if warning:
            self.tg.send_html(self.admin, "⚠️ " + html.escape(warning), reply_to=poll["message_id"])
        return poll

    # --- kanalga chiqarish ---
    @staticmethod
    def _parts(msg: dict) -> list[dict]:
        """Qoralama xabaridan kanalga chiqadigan qismlarni yig'adi (rasm + matn/so'rovnoma)."""
        parts = []
        rep = msg.get("reply_to_message") or {}
        if rep.get("photo") and rep.get("from", {}).get("is_bot"):
            parts.append(_photo_part(rep))
        if msg.get("photo"):
            parts.append(_photo_part(msg))
        elif msg.get("poll"):
            p = msg["poll"]
            parts.append({"type": "poll", "question": p["question"], "options": [o["text"] for o in p["options"]],
                          "quiz": p.get("type") == "quiz", "correct": p.get("correct_option_id"),
                          "explanation": p.get("explanation"), "explanation_entities": p.get("explanation_entities")})
        elif msg.get("text"):
            parts.append({"type": "text", "text": msg["text"], "entities": msg.get("entities")})
        return parts

    def publish(self, parts: list[dict], key: str | None = None) -> None:
        for part in parts:
            if part["type"] == "text":
                # Formatlash (qalin, kursiv, havolalar) entities orqali aynan ko'chiriladi.
                self.tg.call("sendMessage", chat_id=self.channel, text=part["text"], entities=part.get("entities"),
                             link_preview_options={"is_disabled": True})
            elif part["type"] == "photo":
                self.tg.call("sendPhoto", chat_id=self.channel, photo=part["file_id"], caption=part.get("caption"),
                             caption_entities=part.get("caption_entities"))
            elif part["type"] == "poll":
                quiz = part.get("quiz") and part.get("correct") is not None
                self.tg.call("sendPoll", chat_id=self.channel, question=part["question"],
                             options=[{"text": o} for o in part["options"]], is_anonymous=True,
                             type="quiz" if quiz else "regular",
                             correct_option_id=part.get("correct") if quiz else None,
                             explanation=part.get("explanation") if quiz else None,
                             explanation_entities=part.get("explanation_entities") if quiz else None)
        history.add(_preview(parts), key)

    def _mark(self, chat_id, mid, keyboard) -> None:
        try:
            self.tg.call("editMessageReplyMarkup", chat_id=chat_id, message_id=mid, reply_markup=keyboard)
        except TelegramError:
            pass  # xabar o'chirilgan yoki o'zgarmagan bo'lsa, muhim emas

    def publish_due(self) -> int:
        """Vaqti kelgan navbatdagi postlarni kanalga chiqaradi."""
        due = schedule.pop_due()
        for item in due:
            try:
                self.publish(item["parts"], _key(item["admin_chat"], item["admin_mid"]))
                self._mark(item["admin_chat"], item["admin_mid"], DONE_KEYBOARD)
            except Exception as e:
                log.exception("Navbatdagi post chiqmadi")
                self.tg.call("sendMessage", chat_id=self.admin,
                             text=f"⚠️ Navbatdagi post chiqmadi: {str(e)[:300]}\n\n{item.get('preview', '')[:200]}")
        return len(due)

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
        action = cq.get("data") or ""
        note = None

        key = _key(chat_id, mid)
        immediate = action in ("now", "ok") or (action == "q" and not config.publish_times())
        queued = schedule.find(chat_id, mid) if action in ("now", "ok", "q") else None

        # Bot bir necha daqiqada bir uyg'onadi: tugma ikki marta bosilsa, post ikki marta chiqmasin.
        if action in ("now", "ok", "q") and history.published(key):
            self._mark(chat_id, mid, DONE_KEYBOARD)
            note = "Bu post allaqachon kanalga joylangan"
        elif action == "q" and queued:
            note = f"Bu post allaqachon navbatda: {schedule.fmt(queued['due'])}"
        elif immediate:
            if queued:
                schedule.remove(queued["id"])
            self.publish(self._parts(msg), key)
            self._mark(chat_id, mid, DONE_KEYBOARD)
            note = "Kanalga joylandi ✅"
        elif action == "q":
            parts = self._parts(msg)
            item = schedule.add(parts, chat_id, mid, _preview(parts))
            when = schedule.fmt(item["due"])
            self._mark(chat_id, mid, _queued_keyboard(item))
            note = f"Navbatga qo'shildi: {when}"
        elif action.startswith(("pub:", "del:")):
            note = self._queue_action(action, chat_id, mid)
        elif action == "redo":
            self._redo(msg, chat_id, mid)
            note = "Yangi variant tayyor"
        elif action == "no":
            self._delete_draft(msg, chat_id, mid)

        try:
            self.tg.call("answerCallbackQuery", callback_query_id=cq["id"], text=note)
        except TelegramError:
            pass  # 15 daqiqadan eski tugma bosishlariga javob berib bo'lmaydi, bu normal

    def _queue_action(self, action: str, chat_id, mid) -> str:
        kind, item_id = action.split(":", 1)
        item = schedule.remove(item_id)
        if not item:
            note = "Bu post navbatda yo'q (allaqachon chiqqan yoki bekor qilingan)"
        elif kind == "pub":
            self.publish(item["parts"], _key(item["admin_chat"], item["admin_mid"]))
            self._mark(item["admin_chat"], item["admin_mid"], DONE_KEYBOARD)
            note = "Kanalga joylandi ✅"
        else:
            self._mark(item["admin_chat"], item["admin_mid"], DRAFT_KEYBOARD)
            note = "Navbatdan olindi"
        if item and mid != item["admin_mid"]:  # /navbat ro'yxatidan bosilgan bo'lsa, ro'yxatni yangilaymiz
            text, kb = self._queue_view()
            try:
                self.tg.edit_html(chat_id, mid, text, reply_markup=kb)
            except TelegramError:
                pass
        return note

    def _queue_view(self) -> tuple[str, dict | None]:
        items = schedule.load()
        if not items:
            return "📭 Navbat bo'sh.", None
        lines, rows = ["<b>⏰ Navbatdagi postlar:</b>", ""], []
        for n, item in enumerate(items, 1):
            lines.append(f"{n}) <b>{schedule.fmt(item['due'])}</b>: {html.escape(_clip(item.get('preview', ''), 70))}")
            rows.append([{"text": f"⚡ {n}: hozir", "callback_data": f"pub:{item['id']}"},
                         {"text": f"🗑 {n}: bekor", "callback_data": f"del:{item['id']}"}])
        return "\n".join(lines), {"inline_keyboard": rows}

    def _delete_draft(self, msg: dict, chat_id, mid) -> None:
        rep = msg.get("reply_to_message") or {}
        try:
            self.tg.call("deleteMessage", chat_id=chat_id, message_id=mid)
            if rep.get("from", {}).get("is_bot") and rep.get("photo"):
                self.tg.call("deleteMessage", chat_id=chat_id, message_id=rep["message_id"])
        except TelegramError:
            self._mark(chat_id, mid, {"inline_keyboard": [[{"text": "❌ Bekor qilindi", "callback_data": "noop"}]]})

    def _redo(self, msg: dict, chat_id, mid) -> None:
        rep = msg.get("reply_to_message") or {}
        if msg.get("poll"):
            self.send_quiz(_topic_from_caption(rep.get("caption", "")))
            self._delete_draft(msg, chat_id, mid)
            return
        old = msg.get("text") or msg.get("caption") or ""
        new = writer.rewrite(old, client=self.ai)
        has_photo = bool(msg.get("photo") or rep.get("photo"))
        no_image = (new.get("image") or {}).get("kind", "none") == "none"
        if not has_photo and no_image:
            self.tg.edit_html(chat_id, mid, new["text"], reply_markup=DRAFT_KEYBOARD)
        else:
            self._send_post(new)
            self._delete_draft(msg, chat_id, mid)

    def _on_message(self, msg: dict) -> None:
        if msg.get("from", {}).get("id") != self.admin or msg.get("chat", {}).get("type") != "private":
            return
        text = (msg.get("text") or "").strip()
        if not text:
            return
        cmd = text.split()[0].split("@")[0].lower()
        arg = text[len(text.split()[0]):].strip() if cmd.startswith("/") else ""

        if cmd in ("/start", "/help", "/yordam"):
            self.tg.send_html(self.admin, HELP)
        elif cmd == "/reja":
            self.tg.send_html(self.admin, writer.content_plan(recent=history.recent(), client=self.ai))
        elif cmd == "/navbat":
            view, kb = self._queue_view()
            self.tg.send_html(self.admin, view, reply_markup=kb)
        elif cmd == "/test":
            self.send_quiz(arg or None)
        elif cmd == "/youtube":
            self.tg.send_html(self.admin, writer.youtube_script(arg or "kanal mavzularidan biri", client=self.ai))
        elif cmd == "/reklama":
            self.tg.send_html(self.admin, writer.ad_texts(arg or "kanalga obunachi yig'ish", client=self.ai))
        elif cmd == "/insta":
            self._send_instagram(arg or None)
        elif cmd == "/post":
            self.send_draft(arg or None)
        elif self._is_draft_reply(msg):
            self._rewrite_by_reply(msg["reply_to_message"], text)
        else:
            self.send_draft(text)

    @staticmethod
    def _is_draft_reply(msg: dict) -> bool:
        reply = msg.get("reply_to_message") or {}
        return bool(reply.get("from", {}).get("is_bot") and (reply.get("text") or reply.get("caption")
                                                              or reply.get("poll")))

    def _rewrite_by_reply(self, reply: dict, instruction: str) -> None:
        if reply.get("poll"):
            topic = _topic_from_caption((reply.get("reply_to_message") or {}).get("caption", ""))
            self.send_quiz(f"{topic or 'shu mavzu'}. Qo'shimcha talab: {instruction}")
            return
        new = writer.rewrite(reply.get("text") or reply.get("caption") or "", instruction=instruction, client=self.ai)
        self._send_post(new)

    def _send_instagram(self, topic: str | None) -> None:
        post = writer.instagram_post(topic, client=self.ai)
        png = self._render(post.get("image")) or self._render(
            {"kind": "formula", "title": _clip(strip_html(post.get("text", "")), 60), "lines": [topic or ""]})
        caption = strip_html(post.get("text", ""))
        if png is None:
            self.tg.send_html(self.admin, html.escape(caption))
            return
        photo = self.tg.send_photo(self.admin, png, caption="📸 Instagram uchun rasm (saqlab oling)", html=False)
        self.tg.call("sendMessage", chat_id=self.admin, text=caption[:4096],
                     reply_parameters={"message_id": photo["message_id"]})


def _key(chat_id, mid) -> str:
    """Qoralamaning yagona belgisi: admin chatidagi xabar."""
    return f"{chat_id}:{mid}"


def _photo_part(m: dict) -> dict:
    return {"type": "photo", "file_id": m["photo"][-1]["file_id"], "caption": m.get("caption"),
            "caption_entities": m.get("caption_entities")}


def _preview(parts: list[dict]) -> str:
    bits = []
    for p in parts:
        if p["type"] == "text":
            bits.append(p["text"])
        elif p["type"] == "photo" and p.get("caption"):
            bits.append(p["caption"])
        elif p["type"] == "poll":
            bits.append(p.get("explanation") or " / ".join(p["options"]))
    return " | ".join(" ".join(b.split()) for b in bits)


def _queued_keyboard(item: dict) -> dict:
    return {"inline_keyboard": [
        [{"text": f"⏰ {schedule.fmt(item['due'])} da chiqadi", "callback_data": "noop"}],
        [{"text": "⚡ Hozir joylash", "callback_data": f"pub:{item['id']}"},
         {"text": "🗑 Navbatdan olish", "callback_data": f"del:{item['id']}"}],
    ]}


def make_bot() -> Bot:
    return Bot(Telegram(config.telegram_token()), config.admin_id(), config.channel_id())
