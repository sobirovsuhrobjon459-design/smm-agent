"""Bot mantiqi: kanalga avtomatik postlar, admin qoralamalari (matn, rasmli post, test) va buyruqlar."""
import html
import logging
import re
import threading

from . import check, config, history, images, writer
from .telegram_api import CAPTION_LIMIT, Telegram, TelegramError, strip_html, visible_len

log = logging.getLogger("smm-agent")

DRAFT_KEYBOARD = {
    "inline_keyboard": [
        [{"text": "⚡ Kanalga joylash", "callback_data": "now"}],
        [{"text": "🔄 Boshqa variant", "callback_data": "redo"}, {"text": "❌ O'chirish", "callback_data": "no"}],
    ]
}
DONE_KEYBOARD = {"inline_keyboard": [[{"text": "✅ Kanalga joylandi", "callback_data": "noop"}]]}
POLL_QUESTION = "To'g'ri javobni belgilang 👇"

HELP = """<b>SMM agent</b> 🤖

Kanalga har kuni 4 ta post o'zim chiqaraman (post va test almashib turadi).
Post ostidagi savol va masalalarga darhol javob beraman. Javob bera olmasam, sizga xabar yuboraman.

<b>Qo'lda post qilish:</b>
• Istalgan matn yozing: shu mavzuda qoralama tayyorlayman
• /post [mavzu]: post (kerak bo'lsa formula yoki grafik rasmi bilan)
• /test [mavzu]: rasmli test savoli + quiz so'rovnoma
• Qoralamaga <i>reply</i> qilib ko'rsatma yozing ("qisqaroq qil", "osonroq misol"): qayta yozaman
Qoralama tugmalari: ⚡ kanalga joylash · 🔄 boshqa variant · ❌ o'chirish

<b>Boshqa buyruqlar:</b>
• /panel: boshqaruv paneli (statistika, izohlar jurnali, sozlamalar). Chatdagi "Panel" tugmasi ham shu
• /reja: 7 kunlik kontent reja
• /insta [mavzu]: Instagram uchun rasm + izoh
• /youtube mavzu: Shorts ssenariysi, sarlavha, teglar
• /reklama maqsad: reklama matnlari va auditoriya
• /holat: sozlamalarni tekshirish (kanal, izohlar guruhi, server)"""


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
        self._publish_lock = threading.Lock()  # tugma ikki marta bosilsa, post ikki marta chiqmasin

    def notify(self, text: str) -> None:
        try:
            self.tg.call("sendMessage", chat_id=self.admin, text=text[:4096])
        except TelegramError:
            log.exception("Adminga xabar yuborilmadi")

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

    # --- post va testni istalgan chatga yuborish ---
    def _deliver_post(self, post: dict, chat_id, keyboard=None) -> list[dict]:
        text = post.get("text", "").strip()
        png = self._render(post.get("image"))
        if png is None:
            return [self.tg.send_html(chat_id, text, reply_markup=keyboard)]
        if visible_len(text) <= CAPTION_LIMIT:
            return [self.tg.send_photo(chat_id, png, caption=text, reply_markup=keyboard)]
        # Izoh rasmga sig'masa: avval rasm, keyin unga javob qilib matn (tugmalar matnda).
        photo = self.tg.send_photo(chat_id, png)
        return [photo, self.tg.send_html(chat_id, text, reply_markup=keyboard, reply_to=photo["message_id"])]

    def _deliver_quiz(self, quiz: dict, chat_id, keyboard=None) -> list[dict]:
        quiz_topic = _clip(quiz.get("topic", ""), 40)
        tag = re.sub(r"[^0-9a-z_]", "", (quiz.get("hashtag") or "").lower())
        caption = (f"🧮 <b>Test</b> · {html.escape(quiz_topic)}\n\n"
                   "✍️ Avval o'zingiz yeching, keyin javobni pastda belgilang. Savol bo'lsa, izohda yozing.\n\n"
                   + (f"#{tag} " if tag else "") + "#test")
        name, handle = config.card_brand()
        sent = []
        try:
            png = images.quiz_card(quiz["question"], quiz["options"], quiz_topic, name, handle)
            sent.append(self.tg.send_photo(chat_id, png, caption=caption))
            question = POLL_QUESTION
        except Exception:
            log.exception("Test rasmi chizilmadi, savol so'rovnoma matniga yoziladi")
            question = _clip(re.sub(r"\$[^$]*\$", lambda m: images._plain_math(m[0]), quiz["question"]), 300)
        sent.append(self.tg.call(
            "sendPoll", chat_id=chat_id, question=question,
            options=[{"text": _clip(o, 100)} for o in quiz["poll_options"]],
            type="quiz", correct_option_id=int(quiz["correct"]),
            explanation=_clip(quiz.get("explanation", ""), 200) or None, is_anonymous=True,
            reply_parameters={"message_id": sent[0]["message_id"]} if sent else None, reply_markup=keyboard))
        return sent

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

    # --- avtomatik postlar (GitHub Actions kuniga 4 marta chaqiradi) ---
    def auto_post(self, kind: str = "post", slot: str | None = None) -> str:
        """Kanalga tasdiqlashsiz bitta post yoki test chiqaradi. Test tekshiruvdan o'tmasa, o'rniga post chiqadi.

        slot: jadvaldagi vaqt ("08:05"); tarixga yoziladi, shu vaqt uchun ikkinchi marta post chiqmasin."""
        if kind == "test":
            try:
                quiz, warning = self._make_quiz(None)
            except Exception as e:
                log.exception("Test tuzilmadi")
                quiz, warning = None, str(e)
            if quiz and not warning:
                sent = self._deliver_quiz(quiz, self.channel)
                history.add(f"Test · {quiz.get('topic', '')}: {quiz.get('question', '')}",
                            kind="test", auto=True, slot=slot, mids=[m["message_id"] for m in sent],
                            details=_quiz_details(quiz))
                return "test"
            self.notify(f"⚠️ Test tekshiruvdan o'tmadi, kanalga chiqarilmadi: {warning}\nO'rniga oddiy post chiqadi.")
        post = writer.write_post(recent=history.recent(), client=self.ai)
        sent = self._deliver_post(post, self.channel)
        text = strip_html(post.get("text", ""))
        history.add(text, kind="post", auto=True, slot=slot, mids=[m["message_id"] for m in sent],
                    details={"text": text[:1500]})
        return "post"

    # --- admin qoralamalari ---
    def send_draft(self, topic: str | None = None):
        post = writer.write_post(topic=topic, recent=history.recent(), client=self.ai)
        return self._deliver_post(post, self.admin, DRAFT_KEYBOARD)

    def send_quiz(self, topic: str | None = None):
        quiz, warning = self._make_quiz(topic)
        poll = self._deliver_quiz(quiz, self.admin, DRAFT_KEYBOARD)[-1]
        if warning:
            self.tg.send_html(self.admin, "⚠️ " + html.escape(warning), reply_to=poll["message_id"])
        return poll

    # --- qoralamani kanalga chiqarish ---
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
        mids, photo_mid = [], None
        for part in parts:
            if part["type"] == "text":
                # Formatlash (qalin, kursiv, havolalar) entities orqali aynan ko'chiriladi.
                m = self.tg.call("sendMessage", chat_id=self.channel, text=part["text"], entities=part.get("entities"),
                                 link_preview_options={"is_disabled": True})
            elif part["type"] == "photo":
                m = self.tg.call("sendPhoto", chat_id=self.channel, photo=part["file_id"], caption=part.get("caption"),
                                 caption_entities=part.get("caption_entities"))
                photo_mid = m.get("message_id")
            else:
                quiz = part.get("quiz") and part.get("correct") is not None
                m = self.tg.call("sendPoll", chat_id=self.channel, question=part["question"],
                                 options=[{"text": o} for o in part["options"]], is_anonymous=True,
                                 type="quiz" if quiz else "regular",
                                 correct_option_id=part.get("correct") if quiz else None,
                                 explanation=part.get("explanation") if quiz else None,
                                 explanation_entities=part.get("explanation_entities") if quiz else None,
                                 reply_parameters={"message_id": photo_mid} if photo_mid else None)
            mids.append(m.get("message_id"))
        history.add(_preview(parts), key, mids=[m for m in mids if m])

    def _mark(self, chat_id, mid, keyboard) -> None:
        try:
            self.tg.call("editMessageReplyMarkup", chat_id=chat_id, message_id=mid, reply_markup=keyboard)
        except TelegramError:
            pass  # xabar o'chirilgan yoki o'zgarmagan bo'lsa, muhim emas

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

        if action in ("now", "ok", "q"):  # "ok" va "q": eski qoralamalardagi tugmalar
            key = _key(chat_id, mid)
            with self._publish_lock:
                if history.published(key):
                    note = "Bu post allaqachon kanalga joylangan"
                else:
                    self.publish(self._parts(msg), key)
                    note = "Kanalga joylandi ✅"
            self._mark(chat_id, mid, DONE_KEYBOARD)
        elif action.startswith(("pub:", "del:")):
            note = "Navbat endi yo'q: postlar kanalga avtomatik chiqadi"
        elif action == "redo":
            self._redo(msg, chat_id, mid)
            note = "Yangi variant tayyor"
        elif action == "no":
            self._delete_draft(msg, chat_id, mid)

        try:
            self.tg.call("answerCallbackQuery", callback_query_id=cq["id"], text=note)
        except TelegramError:
            pass  # 15 daqiqadan eski tugma bosishlariga javob berib bo'lmaydi, bu normal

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
            self._deliver_post(new, self.admin, DRAFT_KEYBOARD)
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
        elif cmd == "/panel":
            url = config.public_url().rstrip("/")
            if url:
                self.tg.call("sendMessage", chat_id=self.admin, text="📊 Boshqaruv paneli",
                             reply_markup={"inline_keyboard": [[{"text": "Panelni ochish",
                                                                 "web_app": {"url": url + "/app"}}]]})
            else:
                self.tg.send_html(self.admin, "Panel faqat serverda (Render) ishlaydi.")
        elif cmd in ("/holat", "/check"):
            check.run()  # natijani adminga o'zi yuboradi
        elif cmd == "/reja":
            self.tg.send_html(self.admin, writer.content_plan(recent=history.recent(), client=self.ai))
        elif cmd == "/navbat":
            self.tg.send_html(self.admin, "Navbat endi yo'q: kanalga kuniga 4 ta post avtomatik chiqadi. "
                                          "Qo'lda post uchun mavzu yozing yoki /post, /test.")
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
        self._deliver_post(new, self.admin, DRAFT_KEYBOARD)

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


def _quiz_details(quiz: dict) -> dict:
    """Izohlarga javob berish uchun test haqidagi ma'lumot (savol, variantlar, to'g'ri javob, yechim)."""
    opts = quiz.get("poll_options") or []
    correct = int(quiz.get("correct", 0))
    return {"turi": "test", "savol": quiz.get("question", ""),
            "variantlar": {"ABCD"[i]: o for i, o in enumerate(opts[:4])},
            "togri_javob": "ABCD"[correct] if 0 <= correct <= 3 else "?", "yechim": quiz.get("explanation", "")}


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


def make_bot() -> Bot:
    return Bot(Telegram(config.telegram_token()), config.admin_id(), config.channel_id())
