"""Bot mantiqi (ko'p mijozli): kanal ulash, avtomatik postlar, egasining qoralamalari va buyruqlari.

Bitta umumiy bot ko'p kanalga xizmat qiladi. Har bir kanal egasi (o'qituvchi) botni o'z kanaliga admin qiladi;
bot kanalni taniydi va mijoz sifatida bog'laydi. Platforma egasi (TELEGRAM_ADMIN_ID) mijozlarni boshqaradi.
"""
import contextlib
import html
import logging
import re
import threading

from . import billing, brand as brandmod, config, emoji as emojimod, images, instagram as igmod, schedule, writer
from .db import DB, Tenant, aware, local_day, now
from .telegram_api import CAPTION_LIMIT, TelegramError, strip_html, visible_len

log = logging.getLogger("smm-agent")

DRAFT_KEYBOARD = {
    "inline_keyboard": [
        [{"text": "⚡ Kanalga joylash", "callback_data": "now"}],
        [{"text": "🔄 Boshqa variant", "callback_data": "redo"}, {"text": "❌ O'chirish", "callback_data": "no"}],
    ]
}
DONE_KEYBOARD = {"inline_keyboard": [[{"text": "✅ Kanalga joylandi", "callback_data": "noop"}]]}
POLL_QUESTION = "To'g'ri javobni belgilang 👇"
TRIAL_DAYS = billing.TRIAL_DAYS
STATUS_NAMES = {"setup": "⚙️ Sozlanmoqda (brend anketasi to'ldirilmagan)", "trial": "🎁 Bepul sinov",
                "active": "✅ Faol", "expired": "⛔ Muddati tugagan", "removed": "⛔ Bot kanaldan chiqarilgan",
                "owner": "👑 Egasi (obunasiz, muddatsiz)"}

HELP = """<b>Buyruqlar</b>

• Istalgan matn yozing: shu mavzuda post qoralamasi tayyorlayman
• /post [mavzu], /test [mavzu]: qo'lda post yoki test qoralamasi
• Qoralamaga <i>reply</i> qilib ko'rsatma yozing ("qisqaroq qil"): qayta yozaman
• /panel: boshqaruv paneli (jadval, brend, izohlar, statistika)
• /holat: kanal, izohlar guruhi va obuna holati
• /dizayn: post rasmlari dizaynini tanlash
• /emoji: premium emojilaringizni postlarga qo'shish
• /kanallar: kanallarim: yangi kanal ulash yoki kanalni uzish
• /obuna: tariflar va to'lov
• /reja: 7 kunlik kontent reja
• /insta [mavzu], /youtube mavzu, /reklama maqsad
• /instagram: Instagram akkauntni ulash · /tahlil: akkaunt tahlili
• /target [kunlik byudjet] [kun]: postni reklama qilish · /target holat: natijalar

Qoralama tugmalari: ⚡ kanalga joylash · 🔄 boshqa variant · ❌ o'chirish"""


# Telegram'da "/" yozilganda chiqadigan buyruqlar ro'yxati (setMyCommands)
COMMANDS = [
    ("post", "Post qoralamasi (mavzu yozish mumkin)"),
    ("test", "Test qoralamasi (mavzu yozish mumkin)"),
    ("dizayn", "Post rasmlari dizaynini tanlash"),
    ("emoji", "Premium emojilarni postlarga qo'shish"),
    ("kanallar", "Kanallarim: ulash va uzish"),
    ("panel", "Boshqaruv paneli"),
    ("holat", "Kanal va obuna holati"),
    ("obuna", "Tariflar va to'lov"),
    ("reja", "7 kunlik kontent reja"),
    ("insta", "Instagram uchun post va rasm"),
    ("youtube", "YouTube video ssenariysi"),
    ("reklama", "Reklama matnlari"),
    ("instagram", "Instagram akkauntni ulash"),
    ("tahlil", "Instagram akkaunt tahlili"),
    ("target", "Instagram postni reklama qilish (target)"),
    ("yordam", "Barcha buyruqlar"),
]
ADMIN_COMMANDS = [("mijozlar", "Barcha mijozlar va xarajat"), ("uzaytir", "Obunani uzaytirish: /uzaytir 3 30")]


def setup_commands(tg, admin_id: int) -> None:
    """Buyruqlar menyusi: hamma uchun va platforma egasiga qo'shimcha admin buyruqlari bilan."""
    def fmt(items):
        return [{"command": c, "description": d} for c, d in items]
    tg.call("setMyCommands", commands=fmt(COMMANDS), scope={"type": "all_private_chats"})
    tg.call("setMyCommands", commands=fmt(COMMANDS + ADMIN_COMMANDS), scope={"type": "chat", "chat_id": admin_id})


def _clip(text: str, limit: int) -> str:
    text = " ".join((text or "").split())
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def _topic_from_caption(caption: str) -> str | None:
    first = (caption or "").split("\n", 1)[0]
    return first.split("·", 1)[1].strip() if "·" in first else None


def _name(user: dict) -> str:
    return " ".join(x for x in ((user or {}).get("first_name"), (user or {}).get("last_name")) if x)


class Bot:
    def __init__(self, tg, db: DB, platform_admin: int, username: str = "", public_url: str = "", ai=None):
        self.tg = tg
        self.db = db
        self.admin = platform_admin  # platforma egasi
        self.username = username
        self.public_url = public_url.rstrip("/")
        self.ai = ai  # testlar uchun soxta Claude mijozi
        self._publish_lock = threading.Lock()  # tugma ikki marta bosilsa, post ikki marta chiqmasin

    # --- yordamchilar ---
    def notify(self, chat_id: int, text: str, **kw) -> None:
        try:
            self.tg.call("sendMessage", chat_id=chat_id, text=text[:4096],
                         link_preview_options={"is_disabled": True}, **kw)
        except TelegramError:
            log.exception("Xabar yuborilmadi")

    @contextlib.contextmanager
    def using(self, t: Tenant):
        """Shu mijozning brendi bilan yozish va Claude xarajatini unga yozish."""
        text = brandmod.text(t.brand, t.channel_title, t.channel_username)
        favs = self._emoji(t)
        if favs:
            text += ("\n- Sevimli emojilar (o'rinli joyda faqat shulardan foydalan, boshqa emoji qo'shma): "
                     + " ".join(favs))
        brand = t.brand or {}
        with writer.for_brand(text, on_usage=lambda m, i, o: self.db.add_usage(t.id, m, i, o),
                              subject=brand.get("subject", ""), stem=brandmod.is_stem(brand)):
            yield

    @staticmethod
    def _theme(t: Tenant) -> str | None:
        """Kanal tanlagan rasm dizayni (tanlanmagan bo'lsa None: standart dizayn)."""
        name = (t.settings or {}).get("card_theme")
        return name if name in config.CARD_THEMES else None

    @staticmethod
    def _emoji(t: Tenant) -> dict[str, str]:
        """Egasining premium emoji to'plami: {oddiy emoji: custom_emoji_id}."""
        return emojimod.clean((t.settings or {}).get("emoji"))

    # Premium emoji bilan yuborish: Telegram rad etsa (masalan, kanalda), oddiy emoji bilan qayta yuboriladi.
    def send_rich(self, t: Tenant, chat_id, text: str, **kw):
        rich = emojimod.apply(text, self._emoji(t))
        if rich != text:
            try:
                return self.tg.send_html(chat_id, rich, **kw)
            except TelegramError as e:
                log.info("Premium emoji qabul qilinmadi (%s), oddiy emoji bilan yuboriladi", e)
        return self.tg.send_html(chat_id, text, **kw)

    def _photo_rich(self, t: Tenant, chat_id, png: bytes, caption: str | None = None, **kw):
        rich = emojimod.apply(caption, self._emoji(t)) if caption else caption
        if rich != caption:
            try:
                return self.tg.send_photo(chat_id, png, caption=rich, **kw)
            except TelegramError as e:
                log.info("Premium emoji qabul qilinmadi (%s), oddiy emoji bilan yuboriladi", e)
        return self.tg.send_photo(chat_id, png, caption=caption, **kw)

    def _edit_rich(self, t: Tenant, chat_id, mid, text: str, **kw):
        rich = emojimod.apply(text, self._emoji(t))
        if rich != text:
            try:
                return self.tg.edit_html(chat_id, mid, rich, **kw)
            except TelegramError as e:
                log.info("Premium emoji qabul qilinmadi (%s)", e)
        return self.tg.edit_html(chat_id, mid, text, **kw)

    def _card(self, t: Tenant) -> tuple[str, str]:
        return brandmod.card_title(t.brand, t.channel_title), (f"@{t.channel_username}" if t.channel_username else "")

    def leave(self, chat_id: int | None) -> None:
        """Bot chatdan chiqadi (kanalni uzishda). Xato bo'lsa ham davom etadi: bot allaqachon chiqarilgan bo'lishi mumkin."""
        if not chat_id:
            return
        try:
            self.tg.call("leaveChat", chat_id=chat_id)
        except Exception:
            log.warning("Bot %s chatidan chiqa olmadi", chat_id, exc_info=True)

    def disconnect(self, t: Tenant) -> None:
        """Kanalni uzish: postlar va izohlarga javob to'xtaydi, bot kanal va guruhdan chiqadi.
        Obuna muddati va brend saqlanadi: bot qayta admin qilinsa, kanal shu holatida davom etadi."""
        self.db.update_tenant(t.id, removed=True)
        self.leave(t.channel_id)
        self.leave(t.group_id)
        tail = ("Qayta ulash uchun botni kanalga yana admin qiling: brend va jadval saqlangan." if t.is_owner else
                "Qayta ulash uchun botni kanalga yana admin qiling: obuna muddati saqlangan.")
        self.notify(t.owner_id, f"🔌 «{t.channel_title}» kanali uzildi: postlar va izohlarga javob to'xtadi. {tail}")

    def channel_link(self) -> str:
        return f"https://t.me/{self.username}?startchannel&admin=post_messages+edit_messages+delete_messages"

    def group_link(self) -> str:
        return f"https://t.me/{self.username}?startgroup&admin=delete_messages"

    def panel_button(self, text: str = "📊 Panelni ochish", page: str = "") -> dict | None:
        if not self.public_url:
            return None
        return {"text": text, "web_app": {"url": f"{self.public_url}/app{('#' + page) if page else ''}"}}

    # --- rasmlar ---
    def _render(self, spec: dict | None, t: Tenant) -> bytes | None:
        if not spec or spec.get("kind") in (None, "none"):
            return None
        name, handle = self._card(t)
        try:
            if spec["kind"] == "formula":
                return images.formula_card(spec.get("title", ""), spec.get("lines") or [], name, handle,
                                           theme_name=self._theme(t))
            if spec["kind"] == "graph":
                return images.graph_card(spec.get("title", ""), spec.get("functions") or [],
                                         float(spec.get("x_min", -5)), float(spec.get("x_max", 5)), name, handle,
                                         theme_name=self._theme(t))
        except Exception:
            log.exception("Rasm chizilmadi, post rasmsiz yuboriladi")
        return None

    # --- post va testni istalgan chatga yuborish ---
    def _deliver_post(self, post: dict, chat_id, t: Tenant, keyboard=None) -> list[dict]:
        text = post.get("text", "").strip()
        png = self._render(post.get("image"), t)
        if png is None:
            return [self.send_rich(t, chat_id, text, reply_markup=keyboard)]
        if visible_len(text) <= CAPTION_LIMIT:
            return [self._photo_rich(t, chat_id, png, caption=text, reply_markup=keyboard)]
        photo = self.tg.send_photo(chat_id, png)
        return [photo, self.send_rich(t, chat_id, text, reply_markup=keyboard, reply_to=photo["message_id"])]

    def _deliver_quiz(self, quiz: dict, chat_id, t: Tenant, keyboard=None) -> list[dict]:
        """Test bitta xabar: rasm (savol va variantlar) so'rovnomaning o'zida (Bot API 10.0, sendPoll media).
        Telegram rad etsa, eski usul: rasm alohida, so'rovnoma unga javob sifatida."""
        quiz_topic = _clip(quiz.get("topic", ""), 40)
        tag = re.sub(r"[^0-9a-z_]", "", (quiz.get("hashtag") or "").lower())
        name, handle = self._card(t)
        poll = dict(options=[{"text": _clip(o, 100)} for o in quiz["poll_options"]],
                    type="quiz", correct_option_id=int(quiz["correct"]),
                    explanation=_clip(quiz.get("explanation", ""), 200) or None, is_anonymous=True, reply_markup=keyboard)
        try:
            png = images.quiz_card(quiz["question"], quiz["options"], quiz_topic, name, handle,
                                   theme_name=self._theme(t))
        except Exception:
            log.exception("Test rasmi chizilmadi, savol so'rovnoma matniga yoziladi")
            png = None
        if png:
            question = _clip(f"🧮 Test · {quiz_topic}\n{POLL_QUESTION}", 300)
            try:
                return [self.tg.call_files("sendPoll", {"card": ("test.png", png, "image/png")}, chat_id=chat_id,
                                           question=question, media={"type": "photo", "media": "attach://card"},
                                           **poll)]
            except TelegramError:
                log.exception("Rasmli so'rovnoma yuborilmadi, rasm va so'rovnoma alohida yuboriladi")
            caption = (f"🧮 <b>Test</b> · {html.escape(quiz_topic)}\n\n"
                       "✍️ Avval o'zingiz yeching, keyin javobni pastda belgilang. Savol bo'lsa, izohda yozing.\n\n"
                       + (f"#{tag} " if tag else "") + "#test")
            first = self.tg.send_photo(chat_id, png, caption=caption)
            return [first, self.tg.call("sendPoll", chat_id=chat_id, question=POLL_QUESTION,
                                        reply_parameters={"message_id": first["message_id"]}, **poll)]
        question = _clip(re.sub(r"\$[^$]*\$", lambda m: images._plain_math(m[0]), quiz["question"]), 300)
        return [self.tg.call("sendPoll", chat_id=chat_id, question=question, **poll)]

    def _make_quiz(self, t: Tenant, topic: str | None) -> tuple[dict, str | None]:
        """Test tuzadi va mustaqil tekshiradi. Ikki urinishda ham mos kelmasa, ogohlantirish qaytaradi."""
        warning = None
        recent = self.db.recent_previews(t.id)
        for _ in range(2):
            quiz = writer.write_quiz(topic=topic, recent=recent, client=self.ai)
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

    # --- avtomatik postlar (rejalashtiruvchi chaqiradi) ---
    def auto_post(self, t: Tenant, kind: str = "post", slot: str | None = None, post_id: int | None = None) -> str:
        """Kanalga tasdiqlashsiz bitta post yoki test chiqaradi. Test tekshiruvdan o'tmasa, o'rniga post chiqadi."""
        with self.using(t):
            if kind == "test":
                try:
                    quiz, warning = self._make_quiz(t, None)
                except Exception as e:
                    log.exception("Test tuzilmadi")
                    quiz, warning = None, str(e)
                if quiz and not warning:
                    sent = self._deliver_quiz(quiz, t.channel_id, t)
                    self.db.finish_post(post_id, t.id, kind="test", auto=True, mids=[m["message_id"] for m in sent],
                                        preview=f"Test · {quiz.get('topic', '')}: {quiz.get('question', '')}",
                                        details=_quiz_details(quiz))
                    return "test"
                self.notify(t.owner_id, f"⚠️ Test tekshiruvdan o'tmadi, kanalga chiqarilmadi: {warning}\n"
                                        "O'rniga oddiy post chiqadi.")
            post = writer.write_post(recent=self.db.recent_previews(t.id), client=self.ai)
            sent = self._deliver_post(post, t.channel_id, t)
            text = strip_html(post.get("text", ""))
            self.db.finish_post(post_id, t.id, kind="post", auto=True, mids=[m["message_id"] for m in sent],
                                preview=text, details={"text": text[:1500]})
            return "post"

    # --- egasining qoralamalari ---
    def send_draft(self, t: Tenant, topic: str | None = None):
        with self.using(t):
            post = writer.write_post(topic=topic, recent=self.db.recent_previews(t.id), client=self.ai)
            return self._deliver_post(post, t.owner_id, t, DRAFT_KEYBOARD)

    def send_quiz(self, t: Tenant, topic: str | None = None):
        with self.using(t):
            quiz, warning = self._make_quiz(t, topic)
            poll = self._deliver_quiz(quiz, t.owner_id, t, DRAFT_KEYBOARD)[-1]
        if warning:
            self.tg.send_html(t.owner_id, "⚠️ " + html.escape(warning), reply_to=poll["message_id"])
        return poll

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
            photo = ((p.get("media") or {}).get("photo") or [{}])[-1].get("file_id")  # rasmli so'rovnoma (Bot API 10.0)
            parts.append({"type": "poll", "question": p["question"], "options": [o["text"] for o in p["options"]],
                          "quiz": p.get("type") == "quiz", "correct": p.get("correct_option_id"),
                          "explanation": p.get("explanation"), "explanation_entities": p.get("explanation_entities"),
                          "photo": photo})
        elif msg.get("text"):
            parts.append({"type": "text", "text": msg["text"], "entities": msg.get("entities")})
        return parts

    def _send_entities(self, method: str, field: str, **params):
        """Qoralamadagi premium emojilar bilan kanalga yuboradi; rad etilsa, ularsiz qayta urinadi."""
        try:
            return self.tg.call(method, **params)
        except TelegramError as e:
            if not emojimod.has_custom(params.get(field)):
                raise
            log.info("Kanal premium emojini qabul qilmadi (%s), oddiy emoji bilan chiqadi", e)
            return self.tg.call(method, **{**params, field: emojimod.strip_entities(params.get(field))})

    def publish(self, t: Tenant, parts: list[dict], key: str | None = None) -> None:
        mids, photo_mid = [], None
        for part in parts:
            if part["type"] == "text":
                m = self._send_entities("sendMessage", "entities", chat_id=t.channel_id, text=part["text"],
                                        entities=part.get("entities"), link_preview_options={"is_disabled": True})
            elif part["type"] == "photo":
                m = self._send_entities("sendPhoto", "caption_entities", chat_id=t.channel_id, photo=part["file_id"],
                                        caption=part.get("caption"), caption_entities=part.get("caption_entities"))
                photo_mid = m.get("message_id")
            else:
                quiz = part.get("quiz") and part.get("correct") is not None
                m = self.tg.call("sendPoll", chat_id=t.channel_id, question=part["question"],
                                 media={"type": "photo", "media": part["photo"]} if part.get("photo") else None,
                                 options=[{"text": o} for o in part["options"]], is_anonymous=True,
                                 type="quiz" if quiz else "regular",
                                 correct_option_id=part.get("correct") if quiz else None,
                                 explanation=part.get("explanation") if quiz else None,
                                 explanation_entities=part.get("explanation_entities") if quiz else None,
                                 reply_parameters={"message_id": photo_mid} if photo_mid else None)
            mids.append(m.get("message_id"))
        kind = "test" if any(p["type"] == "poll" for p in parts) else "post"
        self.db.finish_post(None, t.id, kind=kind, preview=_preview(parts), mids=[m for m in mids if m], key=key)

    def _mark(self, chat_id, mid, keyboard) -> None:
        try:
            self.tg.call("editMessageReplyMarkup", chat_id=chat_id, message_id=mid, reply_markup=keyboard)
        except TelegramError:
            pass  # xabar o'chirilgan yoki o'zgarmagan bo'lsa, muhim emas

    # --- update'lar ---
    def handle(self, update: dict) -> None:
        if "my_chat_member" in update:
            self.on_membership(update["my_chat_member"])
        elif "callback_query" in update:
            self._on_button(update["callback_query"])
        elif "message" in update and (update["message"].get("chat") or {}).get("type") == "private":
            self._on_private(update["message"])

    # --- kanal va guruhni ulash ---
    def on_membership(self, m: dict) -> None:
        chat, who = m.get("chat") or {}, m.get("from") or {}
        new = m.get("new_chat_member") or {}
        status = new.get("status")
        if chat.get("type") == "channel":
            if status == "administrator":
                self._link_channel(chat, who, new)
            elif status in ("left", "kicked", "member"):
                t = self.db.tenant_by_channel(chat["id"])
                if t and not t.removed:
                    self.db.update_tenant(t.id, removed=True)
                    self.notify(t.owner_id, f"⛔ Bot «{t.channel_title}» kanalidan chiqarildi yoki adminlikdan olindi. "
                                            "Postlar va izohlarga javob to'xtadi. Qayta ulash uchun botni yana admin qiling.")
        elif chat.get("type") in ("group", "supergroup"):
            if status in ("member", "administrator"):
                self._link_group(chat, who, status)
            elif status in ("left", "kicked"):
                t = self.db.tenant_by_group(chat["id"])
                if t:
                    self.db.update_tenant(t.id, group_id=None)
                    self.notify(t.owner_id, "ℹ️ Bot izohlar guruhidan chiqarildi: izohlarga javob berilmaydi.")

    def _link_channel(self, chat: dict, who: dict, member: dict) -> None:
        if not who.get("id") or who.get("is_bot"):
            return
        if not member.get("can_post_messages"):
            self.notify(who["id"], f"⚠️ Bot «{chat.get('title', '')}» kanalida admin, lekin «Post joylash» huquqi yo'q. "
                                   "Kanal → Administratorlar → bot → «Post joylash» ni yoqing.")
            return
        try:
            info = self.tg.call("getChat", chat_id=chat["id"])
        except TelegramError:
            info = {}
        t, created = self.db.link_channel(chat["id"], who["id"], _name(who), chat.get("username") or "",
                                          chat.get("title") or "", group_id=None)
        linked = info.get("linked_chat_id")
        steps = [f"✅ <b>«{html.escape(t.channel_title)}» kanali ulandi!</b>", ""]
        if t.is_owner:
            steps += ["👑 Bu sizning kanalingiz: obunasiz, muddatsiz va cheklovsiz ishlaydi.", ""]
        if not brandmod.is_complete(t.brand):
            steps += ["<b>1. Brend anketasini to'ldiring</b> (2 daqiqa): fan, auditoriya, uslub.",
                      "To'ldirganingizdan keyin postlar chiqa boshlaydi." if t.is_owner else
                      f"To'ldirganingizdan keyin {TRIAL_DAYS} kunlik bepul sinov boshlanadi.", ""]
        if linked:
            steps += ["<b>2. Izohlarga javob</b>: botni kanalning izohlar guruhiga ham qo'shing (pastdagi tugma)."]
        else:
            steps += ["<b>2. Izohlarga javob</b> (ixtiyoriy): kanalga muhokama guruhi ulang "
                      "(Kanal → Tahrirlash → Muhokama), keyin botni o'sha guruhga qo'shing."]
        rows = []
        if self.panel_button():
            rows.append([self.panel_button("📝 Brend anketasi", "brand")])
        if linked and self.username:
            rows.append([{"text": "💬 Izohlar guruhiga qo'shish", "url": self.group_link()}])
        self.notify(who["id"], "\n".join(steps), parse_mode="HTML",
                    reply_markup={"inline_keyboard": rows} if rows else None)
        if created and who["id"] != self.admin:
            self.notify(self.admin, f"🆕 Yangi mijoz #{t.id}: {t.channel_title} ({t.channel_ref}), egasi: "
                                    f"{_name(who) or who['id']}")

    def _link_group(self, chat: dict, who: dict, status: str) -> None:
        try:
            info = self.tg.call("getChat", chat_id=chat["id"])
        except TelegramError:
            info = {}
        t = self.db.tenant_by_channel(info.get("linked_chat_id")) if info.get("linked_chat_id") else None
        if not t:
            if who.get("id") and not who.get("is_bot"):
                self.notify(who["id"], "ℹ️ Bu guruh ulangan kanallaringizdan birortasining izohlar guruhi emas. "
                                       "Avval botni kanalga admin qiling, keyin kanalning muhokama guruhiga qo'shing.")
            return
        self.db.update_tenant(t.id, group_id=chat["id"])
        note = "" if status == "administrator" else (
            "\n\nAgar bot izohlarni ko'rmasa, uni guruhda admin qiling.")
        self.notify(t.owner_id, f"✅ Izohlar guruhi ulandi: «{chat.get('title', '')}». "
                                f"Endi post ostidagi savollarga javob beraman.{note}")

    # --- tugmalar ---
    def _on_button(self, cq: dict) -> None:
        t = self.db.tenant_by_owner((cq.get("from") or {}).get("id"))
        msg = cq.get("message") or {}
        chat_id, mid = msg.get("chat", {}).get("id"), msg.get("message_id")
        action = cq.get("data") or ""
        note = None
        if action.startswith("th:"):
            note = self._theme_button((cq.get("from") or {}).get("id"), action, chat_id, mid)
        elif action.startswith(("rm:", "rmok:", "rmno")):
            note = self._remove_button((cq.get("from") or {}).get("id"), action, chat_id, mid)
        elif action.startswith("ig:") and t:
            note = self._ig_button(t, action, chat_id, mid)
        elif not t:
            note = "Avval kanalingizni ulang: /start"
        elif action in ("now", "ok", "q"):
            if not t.is_active():
                note = "Obuna faol emas: /holat"
            else:
                key = f"{chat_id}:{mid}"
                with self._publish_lock:
                    if self.db.published(t.id, key):
                        note = "Bu post allaqachon kanalga joylangan"
                    else:
                        self.publish(t, self._parts(msg), key)
                        note = "Kanalga joylandi ✅"
                self._mark(chat_id, mid, DONE_KEYBOARD)
        elif action == "redo":
            self._redo(t, msg, chat_id, mid)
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

    def _redo(self, t: Tenant, msg: dict, chat_id, mid) -> None:
        rep = msg.get("reply_to_message") or {}
        if msg.get("poll"):
            self.send_quiz(t, _topic_from_caption(rep.get("caption", "")))
            self._delete_draft(msg, chat_id, mid)
            return
        with self.using(t):
            new = writer.rewrite(msg.get("text") or msg.get("caption") or "", client=self.ai)
            has_photo = bool(msg.get("photo") or rep.get("photo"))
            if not has_photo and (new.get("image") or {}).get("kind", "none") == "none":
                self._edit_rich(t, chat_id, mid, new["text"], reply_markup=DRAFT_KEYBOARD)
            else:
                self._deliver_post(new, t.owner_id, t, DRAFT_KEYBOARD)
                self._delete_draft(msg, chat_id, mid)

    # --- kanallarim: ulash va uzish ---
    def send_channels(self, uid: int) -> None:
        mine = self.db.tenants_by_owner(uid)
        lines = ["<b>📢 Kanallarim</b>", ""]
        for t in mine:
            lines.append(f"• <b>{html.escape(t.channel_title or t.channel_ref)}</b> ({html.escape(t.channel_ref)}): "
                         f"{STATUS_NAMES.get(t.status, t.status)}")
        if not mine:
            lines.append("Hali ulangan kanal yo'q.")
        lines += ["", "Yangi kanal ulash: pastdagi tugma orqali botni kanalga admin qiling («Post joylash» huquqi bilan)."]
        rows = [[{"text": f"🔌 Uzish: {_clip(t.channel_title or t.channel_ref, 28)}", "callback_data": f"rm:{t.id}"}]
                for t in mine]
        if self.username:
            rows.append([{"text": "➕ Yangi kanal ulash", "url": self.channel_link()}])
        self.notify(uid, "\n".join(lines), parse_mode="HTML", reply_markup={"inline_keyboard": rows} if rows else None)

    def _remove_button(self, uid, action: str, chat_id, mid) -> str | None:
        if action == "rmno":
            self._mark(chat_id, mid, {"inline_keyboard": [[{"text": "Bekor qilindi", "callback_data": "noop"}]]})
            return "Bekor qilindi"
        kind, _, raw = action.partition(":")
        t = self.db.get_tenant(int(raw)) if raw.isdigit() else None
        if not t or t.owner_id != uid or t.removed:
            return "Kanal topilmadi yoki allaqachon uzilgan"
        if kind == "rm":
            self.notify(uid, f"«{t.channel_title}» kanali uzilsinmi? Bot kanal va izohlar guruhidan chiqadi, "
                             "postlar va izohlarga javob to'xtaydi. Brend va jadval saqlanadi.",
                        reply_markup={"inline_keyboard": [[{"text": "🔌 Ha, uzish", "callback_data": f"rmok:{t.id}"},
                                                           {"text": "Yo'q", "callback_data": "rmno"}]]})
            return None
        self.disconnect(t)
        self._mark(chat_id, mid, {"inline_keyboard": [[{"text": "🔌 Uzildi", "callback_data": "noop"}]]})
        return "Kanal uzildi"

    # --- rasm dizayni ---
    def _theme_keyboard(self, t: Tenant) -> dict:
        cur = self._theme(t) or images.default_theme()
        btns = [{"text": ("✅ " if code == cur else "") + f"{i + 1}. {name.split(' (')[0]}",
                 "callback_data": f"th:{t.id}:{code}"} for i, (code, name) in enumerate(config.CARD_THEMES.items())]
        return {"inline_keyboard": [btns[i:i + 2] for i in range(0, len(btns), 2)]}  # ikki ustun

    def send_themes(self, t: Tenant) -> None:
        """Barcha dizaynlar namunasi (albom) va tanlash tugmalari."""
        codes = list(config.CARD_THEMES)
        try:
            for s in range(0, len(codes), 10):  # Telegram albomida ko'pi bilan 10 ta rasm
                part = list(enumerate(codes))[s:s + 10]
                files = {f"t{i}": (f"{c}.png", images.preview_png(c), "image/png") for i, c in part}
                media = [{"type": "photo", "media": f"attach://t{i}", "caption": f"{i + 1}. {config.CARD_THEMES[c]}"}
                         for i, c in part]
                self.tg.call_files("sendMediaGroup", files, chat_id=t.owner_id, media=media)
        except Exception:
            log.exception("Dizayn namunalari yuborilmadi")
        self.notify(t.owner_id, f"🎨 <b>«{html.escape(t.channel_title)}» kanali rasmlari uchun dizayn tanlang</b>\n"
                                "Test, formula va grafik rasmlari shu uslubda chiqadi.", parse_mode="HTML",
                    reply_markup=self._theme_keyboard(t))

    def _theme_button(self, uid, action: str, chat_id, mid) -> str:
        _, tid, code = (action.split(":") + ["", ""])[:3]
        t = self.db.get_tenant(int(tid)) if tid.isdigit() else None
        if not t or t.owner_id != uid:
            return "Kanal topilmadi"
        if code not in config.CARD_THEMES:
            return "Bunday dizayn yo'q"
        t = self.db.merge_json(t.id, "settings", {"card_theme": code})
        self._mark(chat_id, mid, self._theme_keyboard(t))
        return f"Dizayn: {config.CARD_THEMES[code]} ✅"

    # --- premium emoji ---
    def emoji_command(self, uid: int, text: str, entities: list[dict] | None, arg: str) -> None:
        """/emoji: premium emojilarni saqlash. Xabarda premium emoji bo'lsa qo'shiladi; "tozalash" hammasini o'chiradi.
        To'plam egasining barcha kanallariga yoziladi."""
        mine = self.db.tenants_by_owner(uid)
        if not mine:
            return
        current = self._emoji(mine[-1])
        found = emojimod.from_message(text, entities)
        if arg.lower() in ("tozalash", "o'chirish", "ochirish", "clear"):
            for t in mine:
                self.db.merge_json(t.id, "settings", {"emoji": {}})
            return self.notify(uid, "🧹 Premium emojilar o'chirildi: postlarda oddiy emojilar ishlatiladi.")
        if found:
            merged = {k: v for k, v in current.items() if k not in found}
            merged.update(found)
            merged = dict(list(merged.items())[-emojimod.MAX:])  # eng yangilari qoladi
            for t in mine:
                self.db.merge_json(t.id, "settings", {"emoji": merged})
            head = f"✅ {len(found)} ta premium emoji saqlandi. Postlarda shu emojilar ishlatiladi.\n\n"
            current = merged
        else:
            head = ("✨ <b>Premium emojilar</b>\n\nPremium emojilaringizni menga yuboring: shunchaki emoji paketidan "
                    "tanlab, xabar qilib jo'nating (yoki <code>/emoji</code> dan keyin yozing). Post yozganda ✅, 📌, 🔥 "
                    "kabi oddiy emojilar sizning premium variantingizga almashadi.\n\n")
        lines = [head + (f"<b>To'plam ({len(current)}/{emojimod.MAX}):</b> " + " ".join(current) if current
                         else "To'plam hozircha bo'sh.")]
        lines.append("\nℹ️ Qoralamalar va izohlarga javoblarda premium ko'rinadi. Kanal postlarida Telegram hozircha "
                     "botlarga premium emojini ruxsat bermaydi: u yerda oddiy emoji chiqadi, ruxsat berilsa o'zi "
                     "premium bo'ladi.\nO'chirish: <code>/emoji tozalash</code>")
        self.send_rich(self.db.get_tenant(mine[-1].id), uid, "\n".join(lines))

    # --- shaxsiy xabarlar ---
    def _on_private(self, msg: dict) -> None:
        user = msg.get("from") or {}
        uid = user.get("id")
        text = (msg.get("text") or "").strip()
        if not uid or not text:
            return
        cmd = text.split()[0].split("@")[0].lower()
        arg = text[len(text.split()[0]):].strip() if cmd.startswith("/") else ""
        if uid == self.admin and self._admin_command(cmd, arg):
            return
        t = self.db.tenant_by_owner(uid)
        if cmd in ("/start", "/help", "/yordam") or not t:
            return self._welcome(user, t)
        if cmd in ("/holat", "/status"):
            return self.notify(uid, self.health(t), parse_mode="HTML")
        if cmd == "/panel":
            btn = self.panel_button()
            return self.notify(uid, "📊 Boshqaruv paneli" if btn else "Panel hozircha mavjud emas.",
                               reply_markup={"inline_keyboard": [[btn]]} if btn else None)
        if cmd in ("/obuna", "/tarif", "/tolov"):
            btn = self.panel_button("💳 Tarifni tanlash", "billing")
            return self.notify(uid, self._plans_text(t), parse_mode="HTML",
                               reply_markup={"inline_keyboard": [[btn]]} if btn else None)
        if cmd in ("/kanallar", "/kanal"):
            return self.send_channels(uid)
        if cmd in ("/dizayn", "/design", "/uslub"):
            return self.send_themes(t)
        if cmd in ("/instagram", "/ig"):
            return self.instagram_command(uid, arg, msg.get("message_id"))
        entities = msg.get("entities")
        if cmd in ("/emoji", "/emojilar") or (not cmd.startswith("/") and emojimod.only_custom(text, entities)):
            return self.emoji_command(uid, text, entities, arg)
        if t.status == "setup":
            btn = self.panel_button("📝 Brend anketasi", "brand")
            return self.notify(uid, "Avval brend anketasini to'ldiring: shundan keyin post yozaman.",
                               reply_markup={"inline_keyboard": [[btn]]} if btn else None)
        if not t.is_active():
            btn = self.panel_button("💳 Obunani yangilash", "billing")
            return self.notify(uid, self._renew_text(t), parse_mode="HTML",
                               reply_markup={"inline_keyboard": [[btn]]} if btn else None)
        with self.using(t):
            if cmd == "/reja":
                self.tg.send_html(uid, writer.content_plan(recent=self.db.recent_previews(t.id), client=self.ai))
            elif cmd == "/test":
                self.send_quiz(t, arg or None)
            elif cmd == "/youtube":
                self.tg.send_html(uid, writer.youtube_script(arg or "kanal mavzularidan biri", client=self.ai))
            elif cmd == "/reklama":
                self.tg.send_html(uid, writer.ad_texts(arg or "kanalga obunachi yig'ish", client=self.ai))
            elif cmd == "/insta":
                self._send_instagram(t, arg or None)
            elif cmd in ("/tahlil", "/analiz"):
                self.instagram_report(t)
            elif cmd in ("/target", "/boost"):
                self.target_command(t, arg)
            elif cmd == "/post":
                self.send_draft(t, arg or None)
            elif cmd.startswith("/"):
                self.tg.send_html(uid, HELP)
            elif self._is_draft_reply(msg):
                self._rewrite_by_reply(t, msg["reply_to_message"], text)
            else:
                self.send_draft(t, text)

    def _welcome(self, user: dict, t: Tenant | None) -> None:
        uid = user["id"]
        if not t:
            text = ("👋 <b>Assalomu alaykum!</b>\n\n"
                    "Men o'qituvchilar uchun Telegram kanal yurituvchi yordamchiman:\n"
                    "• har kuni jadval bo'yicha post va testlar chiqaraman;\n"
                    "• post ostidagi o'quvchilar savollariga darhol javob beraman;\n"
                    "• hammasi sizning uslubingizda va faningiz bo'yicha.\n\n"
                    f"🎁 <b>{TRIAL_DAYS} kun bepul.</b>\n\n"
                    "<b>Boshlash:</b> pastdagi tugma orqali meni kanalingizga admin qiling "
                    "(«Post joylash» huquqi bilan).")
            rows = [[{"text": "➕ Kanalga qo'shish", "url": self.channel_link()}]] if self.username else []
            return self.notify(uid, text, parse_mode="HTML", reply_markup={"inline_keyboard": rows} if rows else None)
        rows = [[b] for b in (self.panel_button(),) if b]
        self.notify(uid, self.health(t) + "\n\n" + HELP, parse_mode="HTML",
                    reply_markup={"inline_keyboard": rows} if rows else None)

    def health(self, t: Tenant) -> str:
        cfg = billing.effective(self.db, t)
        lines = [f"📢 <b>{html.escape(t.channel_title)}</b> ({html.escape(t.channel_ref)})",
                 f"Holat: {STATUS_NAMES.get(t.status, t.status)}"]
        if t.is_owner:
            lines.append("Muddat: cheksiz")
        elif t.active_until:
            lines.append(f"Muddat: {schedule.fmt_date(t.active_until)}gacha")
        try:
            me = self.tg.call("getChatMember", chat_id=t.channel_id, user_id=self.tg.call("getMe")["id"])
            ok = me.get("status") == "administrator" and me.get("can_post_messages")
            lines.append("✅ Bot kanalda admin" if ok else "❌ Bot kanalda admin emas yoki «Post joylash» huquqi yo'q")
        except TelegramError:
            lines.append("❌ Kanalni tekshirib bo'lmadi")
        lines.append("✅ Izohlar guruhi ulangan" if t.group_id else "➖ Izohlar guruhi ulanmagan")
        lines.append(f"Tarif: {cfg['limits']['name']} (kuniga {cfg['limits']['posts_per_day']} tagacha post)")
        lines.append(f"Jadval: kuniga {len(cfg['schedule'])} ta" + ("" if cfg["auto_posts"] else " (o'chirilgan)"))
        lines.append(f"Bugun chiqdi: {self.db.posts_today(t.id)} ta")
        return "\n".join(lines)

    def _plans_text(self, t: Tenant) -> str:
        if t.is_owner:
            return ("👑 <b>Bu sizning kanalingiz</b>: obuna kerak emas. Post va izohlar cheklovsiz, muddatsiz.\n"
                    "Kanal ulash yoki uzish: /kanallar")
        lines = ["<b>💳 Tariflar</b> (oyiga)", ""]
        for p in self.db.plans(only_active=True):
            lines.append(f"• <b>{html.escape(p.name)}</b>: {p.price:,} so'm — kuniga {p.posts_per_day} ta post, "
                         f"{p.replies_per_day} ta izohga javob".replace(",", " "))
        lines += ["", f"Hozir: {STATUS_NAMES.get(t.status, t.status)}"
                      + (f", {schedule.fmt_date(t.active_until)}gacha" if t.active_until else ""),
                  "To'lov Payme orqali: to'lov o'tishi bilan obuna avtomatik yoqiladi."]
        return "\n".join(lines)

    def _renew_text(self, t: Tenant) -> str:
        return (f"⛔ <b>Obuna muddati tugagan</b> ({schedule.fmt_date(t.active_until)}).\n\n"
                "Postlar va izohlarga javob to'xtatildi. Davom ettirish uchun tarifni tanlab, Payme orqali "
                "to'lang: /obuna")

    # --- platforma egasi buyruqlari ---
    def _admin_command(self, cmd: str, arg: str) -> bool:
        if cmd == "/mijozlar":
            since = local_day(now().replace(day=1))
            costs = self.db.cost_by_tenant(since)
            lines = ["<b>Mijozlar</b>", ""]
            for t in self.db.tenants():
                lines.append(f"#{t.id} {html.escape(t.channel_title)} ({html.escape(t.channel_ref)}) · "
                             f"{STATUS_NAMES.get(t.status, t.status).split(' ', 1)[-1]} · "
                             + ("cheksiz" if t.is_owner else f"{schedule.fmt_date(t.active_until)}gacha")
                             + f" · ${costs.get(t.id, 0):.2f}")
            lines.append("")
            lines.append(f"Shu oy Claude xarajati: ${sum(costs.values()):.2f}")
            self.tg.send_html(self.admin, "\n".join(lines) if len(lines) > 4 else "Hali mijoz yo'q.")
            return True
        if cmd == "/uzaytir":
            parts = arg.split()
            if len(parts) != 2 or not all(p.lstrip("-").isdigit() for p in parts):
                self.notify(self.admin, "Format: /uzaytir <mijoz raqami> <kun>, masalan: /uzaytir 3 30")
                return True
            t = self.db.extend(int(parts[0]), int(parts[1]))
            if not t:
                self.notify(self.admin, "Bunday mijoz yo'q (/mijozlar)")
                return True
            until = schedule.fmt_date(t.active_until)
            self.notify(self.admin, f"✅ #{t.id} {t.channel_title}: {until}gacha")
            self.notify(t.owner_id, f"✅ Obunangiz uzaytirildi: {until}gacha. Rahmat!")
            return True
        return False

    @staticmethod
    def _is_draft_reply(msg: dict) -> bool:
        reply = msg.get("reply_to_message") or {}
        return bool(reply.get("from", {}).get("is_bot") and (reply.get("text") or reply.get("caption")
                                                              or reply.get("poll")))

    def _rewrite_by_reply(self, t: Tenant, reply: dict, instruction: str) -> None:
        if reply.get("poll"):
            topic = _topic_from_caption((reply.get("reply_to_message") or {}).get("caption", ""))
            self.send_quiz(t, f"{topic or 'shu mavzu'}. Qo'shimcha talab: {instruction}")
            return
        new = writer.rewrite(reply.get("text") or reply.get("caption") or "", instruction=instruction, client=self.ai)
        self._deliver_post(new, t.owner_id, t, DRAFT_KEYBOARD)

    def _send_instagram(self, t: Tenant, topic: str | None) -> None:
        post = writer.instagram_post(topic, client=self.ai)
        png = self._render(post.get("image"), t) or self._render(
            {"kind": "formula", "title": _clip(strip_html(post.get("text", "")), 60), "lines": [topic or ""]}, t)
        caption = strip_html(post.get("text", ""))
        if png is None:
            self.tg.send_html(t.owner_id, html.escape(caption))
            return
        photo = self.tg.send_photo(t.owner_id, png, caption="📸 Instagram uchun rasm (saqlab oling)", html=False)
        self.tg.call("sendMessage", chat_id=t.owner_id, text=caption[:4096],
                     reply_parameters={"message_id": photo["message_id"]})


    # --- Instagram: ulash, tahlil, target ---
    # ig_* metodlari bot buyruqlari va Panel (Mini App) uchun umumiy: xatoda igmod.MetaError yoki ValueError beradi.
    def _ig(self, t: Tenant) -> dict:
        """Egasining Instagram ulanishi (istalgan kanalida saqlangan bo'lsa). Har safar bazadan yangidan o'qiladi:
        qo'ldagi Tenant obyekti eskirgan bo'lishi mumkin (ikki marta bosishdan himoya shunga tayanadi)."""
        for x in self.db.tenants_by_owner(t.owner_id):
            data = (x.meta or {}).get("instagram")
            if isinstance(data, dict) and data.get("token"):
                return data
        return {}

    def _save_ig(self, owner_id: int, data: dict) -> None:
        for x in self.db.tenants_by_owner(owner_id):
            self.db.merge_json(x.id, "meta", {"instagram": data})

    @staticmethod
    def ig_public(ig: dict) -> dict:
        """Panelga chiqadigan ma'lumot (tokensiz)."""
        if not ig:
            return {"connected": False, "permissions": igmod.PERMISSIONS}
        return {"connected": True, "username": ig.get("username", ""), "page": ig.get("page_name", ""),
                "ad_account": ig.get("ad_account_id", ""), "currency": ig.get("currency", ""),
                "max_daily": igmod.MAX_DAILY, "max_days": igmod.MAX_DAYS, "permissions": igmod.PERMISSIONS}

    def ig_connect(self, owner_id: int, token: str) -> dict:
        token = (token or "").strip().split()[0] if (token or "").strip() else ""
        if not token:
            raise ValueError("Token bo'sh")
        token = igmod.long_lived(token)
        info = igmod.discover(igmod.Meta(token))
        old = next((x.meta.get("instagram") for x in self.db.tenants_by_owner(owner_id)
                    if isinstance((x.meta or {}).get("instagram"), dict) and x.meta["instagram"].get("token")), {})
        self._save_ig(owner_id, {**info, "token": token, "campaigns": old.get("campaigns", [])})
        return info

    def ig_disconnect(self, owner_id: int) -> None:
        self._save_ig(owner_id, {})

    def _need(self, t: Tenant, ads: bool = False) -> dict:
        ig = self._ig(t)
        if not ig:
            raise ValueError("Avval Instagram akkauntni ulang")
        if ads and not ig.get("ad_account_id"):
            raise ValueError("Reklama hisobi ulanmagan: ads_management ruxsati bilan tokenni qayta ulang")
        return ig

    def ig_stats(self, t: Tenant) -> dict:
        ig = self._need(t)
        return igmod.stats(igmod.fetch(igmod.Meta(ig["token"]), ig["ig_user_id"]))

    def ig_advice(self, t: Tenant, st: dict) -> str:
        with self.using(t):
            return writer.instagram_analysis(st, client=self.ai)

    def ig_media(self, t: Tenant, limit: int = 8) -> list[dict]:
        ig = self._need(t, ads=True)
        media = igmod.Meta(ig["token"]).get(f"{ig['ig_user_id']}/media", fields=igmod.MEDIA_FIELDS,
                                            limit=limit).get("data", [])
        return [{"id": m["id"], "type": igmod.kind_of(m), "caption": _clip(m.get("caption") or "", 120),
                 "likes": int(m.get("like_count") or 0), "comments": int(m.get("comments_count") or 0),
                 "link": m.get("permalink", ""), "date": (m.get("timestamp") or "")[:10]} for m in media]

    def ig_audience(self, t: Tenant, media_id: str) -> dict:
        """Post reklama qilinadimi va Claude taklif qilgan auditoriya."""
        ig = self._need(t, ads=True)
        meta = igmod.Meta(ig["token"])
        ok, why = igmod.boostable(meta, media_id)
        if not ok:
            raise ValueError(f"Bu postni reklama qilib bo'lmaydi: {why}")
        post = meta.get(media_id, fields="caption,permalink")
        with self.using(t):
            aud = writer.target_audience(post.get("caption") or "", client=self.ai)
        return {**aud, "link": post.get("permalink", ""), "currency": ig.get("currency") or "USD"}

    def ig_launch(self, t: Tenant, media_id: str, daily: float, days: int, goal: str, audience: dict,
                  key: str) -> dict:
        """Reklamani yoqadi. key: bir xil tasdiq ikki marta kelsa (tugma yoki panel), ikkinchisi rad etiladi."""
        ig = self._need(t, ads=True)
        if not t.is_active():
            raise ValueError("Obuna faol emas")
        with self._publish_lock:  # ikki marta pul sarflanmasin
            fresh = self._ig(t)
            if key in (fresh.get("launched") or []):
                raise ValueError("Bu reklama allaqachon yoqilgan")
            self._save_ig(t.owner_id, {**fresh, "launched": (fresh.get("launched") or [])[-50:] + [key]})
        gender = audience.get("gender")
        aud = {"age_min": int(audience.get("age_min") or 18), "age_max": int(audience.get("age_max") or 45),
               "genders": {"male": [1], "female": [2]}.get(gender, [])}
        try:
            res = igmod.launch(igmod.Meta(ig["token"]), ig, media_id, daily=float(daily), days=int(days),
                               audience=aud, goal=goal if goal in igmod.GOALS else "faollik")
        except Exception:
            fresh = self._ig(t)
            self._save_ig(t.owner_id, {**fresh, "launched": [k for k in fresh.get("launched") or [] if k != key]})
            raise
        fresh = self._ig(t)
        self._save_ig(t.owner_id, {**fresh, "campaigns": (fresh.get("campaigns") or [])[-19:] + [res]})
        if t.owner_id != self.admin:
            self.notify(self.admin, f"🎯 #{t.id} {t.channel_title}: Instagram reklama yoqildi "
                                    f"({float(daily):g}×{int(days)} {res['currency']})")
        return res

    def ig_campaigns(self, t: Tenant) -> list[dict]:
        ig = self._need(t, ads=True)
        meta, out = igmod.Meta(ig["token"]), []
        for c in reversed((ig.get("campaigns") or [])[-5:]):
            row = {"id": c["campaign_id"], "media_id": c.get("media_id", ""), "daily": c.get("daily"),
                   "days": c.get("days"), "currency": c.get("currency", ""), "end": (c.get("end") or "")[:10]}
            try:
                row.update(igmod.results(meta, c["campaign_id"]))
            except (igmod.MetaError, OSError) as e:
                row["error"] = str(e)
            out.append(row)
        return out

    def ig_set_status(self, t: Tenant, campaign_id: str, active: bool) -> None:
        ig = self._need(t, ads=True)
        if campaign_id not in {c["campaign_id"] for c in ig.get("campaigns") or []}:
            raise ValueError("Kampaniya topilmadi")
        igmod.set_status(igmod.Meta(ig["token"]), campaign_id, "ACTIVE" if active else "PAUSED")

    # bot buyruqlari
    def instagram_command(self, uid: int, arg: str, mid: int | None = None) -> None:
        mine = self.db.tenants_by_owner(uid)
        if not mine:
            return
        t = mine[-1]
        word, _, rest = arg.partition(" ")
        if word.lower() in ("ulash", "connect", "token") and rest.strip():
            if mid:
                with contextlib.suppress(TelegramError):  # token chatda qolmasin
                    self.tg.call("deleteMessage", chat_id=uid, message_id=mid)
            try:
                info = self.ig_connect(uid, rest)
            except (igmod.MetaError, ValueError, OSError) as e:
                return self.notify(uid, f"❌ Instagram ulanmadi: {e}")
            ads = (f"✅ Reklama hisobi: {info['ad_account_id']} ({info['currency']}): /target ishlaydi"
                   if info["ad_account_id"] else
                   "➖ Faol reklama hisobi topilmadi: /target ishlamaydi (ads_management ruxsati va faol hisob kerak)")
            return self.notify(uid, f"✅ <b>Instagram ulandi: @{html.escape(info['username'])}</b>\n"
                                    f"Facebook sahifa: {html.escape(info['page_name'])}\n{ads}\n\n"
                                    "Tahlil: /tahlil · Target: /target", parse_mode="HTML")
        if word.lower() in ("uzish", "ochirish", "o'chirish", "disconnect"):
            self.ig_disconnect(uid)
            return self.notify(uid, "🔌 Instagram uzildi: token o'chirildi. Yoqilgan reklamalar Meta'da o'z "
                                    "muddatigacha ishlaydi (Ads Manager'da to'xtatish mumkin).")
        ig = self._ig(t)
        head = (f"📸 <b>Instagram: @{html.escape(ig.get('username', ''))}</b> ulangan.\n"
                + ("Reklama hisobi: " + html.escape(ig["ad_account_id"]) if ig.get("ad_account_id")
                   else "Reklama hisobi ulanmagan.")
                + "\n\n/tahlil: akkaunt tahlili\n/target: postni reklama qilish\n/target holat: reklama natijalari\n"
                  "Uzish: <code>/instagram uzish</code>") if ig else "📸 <b>Instagram ulanmagan.</b>"
        guide = ("\n\n<b>Ulash:</b>\n1. Instagram akkauntingiz Business yoki Creator bo'lsin va Facebook sahifaga "
                 "ulangan bo'lsin.\n2. developers.facebook.com → Graph API Explorer: ilovani tanlab, shu ruxsatlar "
                 f"bilan token oling: <code>{igmod.PERMISSIONS}</code>.\n"
                 "3. Botga yuboring: <code>/instagram ulash TOKEN</code> (xabar darhol o'chiriladi) "
                 "yoki Panel → Ko'proq → Instagram.")
        self.notify(uid, head + ("" if ig else guide), parse_mode="HTML")

    def _need_ig(self, t: Tenant, ads: bool = False) -> dict | None:
        try:
            return self._need(t, ads)
        except ValueError as e:
            self.notify(t.owner_id, f"📸 {e}: /instagram")
            return None

    def instagram_report(self, t: Tenant) -> None:
        if not self._need_ig(t):
            return
        self.notify(t.owner_id, "🔎 Instagram akkaunt tahlil qilinmoqda…")
        try:
            st = self.ig_stats(t)
        except (igmod.MetaError, OSError) as e:
            return self.notify(t.owner_id, f"❌ Instagram ma'lumotlarini olib bo'lmadi: {e}")
        acc = st["account_28d"]
        lines = [f"📊 <b>@{html.escape(st['username'])}: tahlil</b> (oxirgi {st['analyzed']} ta post)", "",
                 f"👥 Obunachilar: <b>{st['followers']:,}</b> · postlar: {st['media_count']}".replace(",", " "),
                 f"💬 O'rtacha faollik: {st['avg_engagement']} · ER: <b>{st['er']}%</b> ({igmod.er_grade(st['er'])})",
                 f"🗓 Chastota: haftasiga {st['per_week']} ta post"]
        if st["avg_reach"]:
            lines.append(f"👁 O'rtacha qamrov: {st['avg_reach']}")
        if acc:
            lines.append("📈 28 kun: " + ", ".join(f"{igmod.METRIC_NAMES.get(k, k)} {v}" for k, v in acc.items()))
        if st["kinds"]:
            lines.append("🎞 Turlar: " + ", ".join(f"{k} {v['count']} ta (o'rt. {v['avg']})"
                                                   for k, v in st["kinds"].items()))
        if st["best_hours"]:
            lines.append("⏰ Eng yaxshi vaqt: " + ", ".join(st["best_hours"]))
        for i, p in enumerate(st["top"], 1):
            lines.append(f"🏆 {i}. <a href=\"{html.escape(p['link'])}\">{html.escape(p['type'])}</a>: "
                         f"{p['engagement']} faollik · {html.escape(_clip(p['caption'], 60))}")
        self.tg.send_html(t.owner_id, "\n".join(lines))
        if st["analyzed"]:
            self.tg.send_html(t.owner_id, self.ig_advice(t, st))
            if self._ig(t).get("ad_account_id") and st["top"]:
                self.notify(t.owner_id, "🎯 Eng yaxshi postni reklama qilish: /target")

    def target_command(self, t: Tenant, arg: str) -> None:
        ig = self._need_ig(t, ads=True)
        if not ig:
            return
        if arg.strip().lower() in ("holat", "natija", "status"):
            return self._target_status(t)
        nums = [float(x.replace(",", ".")) for x in arg.split() if re.fullmatch(r"\d+([.,]\d+)?", x)]
        daily = nums[0] if nums else 3
        days = int(nums[1]) if len(nums) > 1 else 5
        goal = "q" if "qamrov" in arg.lower() else "f"
        if not 1 <= daily <= igmod.MAX_DAILY or not 1 <= days <= igmod.MAX_DAYS:
            return self.notify(t.owner_id, f"Format: /target [kunlik byudjet 1–{igmod.MAX_DAILY}] "
                                           f"[kun 1–{igmod.MAX_DAYS}] [faollik|qamrov], masalan: /target 5 7")
        try:
            media = self.ig_media(t)
        except (igmod.MetaError, OSError) as e:
            return self.notify(t.owner_id, f"❌ Postlarni olib bo'lmadi: {e}")
        if not media:
            return self.notify(t.owner_id, "Instagram'da hali post yo'q.")
        cur = ig.get("currency") or "USD"
        rows = [[{"text": f"{m['type']} · {_clip(m['caption'] or 'izohsiz', 30)} · ❤️{m['likes']}",
                  "callback_data": f"ig:p:{m['id']}:{daily:g}:{days}:{goal}"}] for m in media]
        self.notify(t.owner_id, f"🎯 <b>Qaysi postni reklama qilamiz?</b>\nByudjet: kuniga {daily:g} {cur} × {days} kun "
                                f"= {daily * days:g} {cur} · maqsad: {igmod.GOALS['qamrov' if goal == 'q' else 'faollik'][0]}"
                                "\nBoshqa byudjet: <code>/target 5 7</code>", parse_mode="HTML",
                    reply_markup={"inline_keyboard": rows})

    def _target_status(self, t: Tenant) -> None:
        try:
            camps = self.ig_campaigns(t)
        except ValueError as e:
            return self.notify(t.owner_id, str(e))
        if not camps:
            return self.notify(t.owner_id, "Bot orqali yoqilgan reklama hali yo'q: /target")
        lines, rows = ["📈 <b>Reklamalar</b>", ""], []
        for c in camps:
            if c.get("error"):
                lines.append(f"• {c['id']}: {html.escape(c['error'])}")
                continue
            lines.append(f"• <b>{c['id']}</b> ({html.escape(c['status'])}): sarf {c['spend']:g} "
                         f"{html.escape(c['currency'])} / {c['daily'] * c['days']:g}, qamrov {c['reach']}, "
                         f"ko'rish {c['impressions']}, klik {c['clicks']}, faollik {c['engagement']}")
            if c["status"] == "ACTIVE":
                rows.append([{"text": f"⏸ To'xtatish {c['id']}", "callback_data": f"ig:stop:{c['id']}"}])
            elif c["status"] == "PAUSED":
                rows.append([{"text": f"▶️ Davom ettirish {c['id']}", "callback_data": f"ig:go:{c['id']}"}])
        self.notify(t.owner_id, "\n".join(lines), parse_mode="HTML",
                    reply_markup={"inline_keyboard": rows} if rows else None)

    def _ig_button(self, t: Tenant, action: str, chat_id, mid) -> str | None:
        parts = action.split(":")
        kind = parts[1] if len(parts) > 1 else ""
        if kind == "no":
            self._mark(chat_id, mid, {"inline_keyboard": [[{"text": "❌ Bekor qilindi", "callback_data": "noop"}]]})
            return "Bekor qilindi"
        try:
            if kind in ("stop", "go") and len(parts) == 3:
                self.ig_set_status(t, parts[2], active=kind == "go")
                self._mark(chat_id, mid, {"inline_keyboard": []})
                return "To'xtatildi ⏸" if kind == "stop" else "Davom etmoqda ▶️"
            if not t.is_active():
                return "Obuna faol emas: /holat"
            if kind == "p" and len(parts) == 6:
                return self._target_preview(t, *parts[2:])
            if kind == "ok" and len(parts) == 9:
                return self._target_launch(t, parts[2:], chat_id, mid)
        except (igmod.MetaError, ValueError, OSError) as e:
            return _clip(str(e), 190)
        return None

    def _target_preview(self, t: Tenant, media_id, daily, days, goal) -> str | None:
        aud = self.ig_audience(t, media_id)
        g = {"all": "a", "male": "m", "female": "w"}[aud["gender"]]
        cur = aud["currency"]
        total = float(daily) * int(days)
        gender = {"all": "hamma", "male": "erkaklar", "female": "ayollar"}[aud["gender"]]
        text = (f"🎯 <b>Targetni tasdiqlang</b>\n\nPost: {html.escape(aud['link'] or media_id)}\n"
                f"Maqsad: {igmod.GOALS['qamrov' if goal == 'q' else 'faollik'][0]}\n"
                f"Auditoriya: O'zbekiston, {aud['age_min']}–{aud['age_max']} yosh, {gender}\n"
                f"<i>{html.escape(aud['reason'])}</i>\n"
                f"Joylar: Instagram lenta, Stories, Reels, Explore\n"
                f"Byudjet: kuniga {float(daily):g} {cur} × {days} kun = <b>{total:g} {cur}</b>\n\n"
                "⚠️ Tasdiqlasangiz, reklama hisobingizdan pul yechila boshlaydi. "
                "Istalgan payt to'xtatish: /target holat")
        cb = f"ig:ok:{media_id}:{daily}:{days}:{goal}:{aud['age_min']}:{aud['age_max']}:{g}"
        self.notify(t.owner_id, text, parse_mode="HTML", reply_markup={"inline_keyboard": [
            [{"text": f"✅ Yoqish ({total:g} {cur})", "callback_data": cb}],
            [{"text": "❌ Bekor qilish", "callback_data": "ig:no"}]]})
        return None

    def _target_launch(self, t: Tenant, p: list[str], chat_id, mid) -> str:
        media_id, daily, days, goal, amin, amax, g = p
        try:
            daily_f, days_i = float(daily), int(days)
            audience = {"age_min": int(amin), "age_max": int(amax),
                        "gender": {"m": "male", "w": "female"}.get(g, "all")}
        except ValueError:
            return "Noto'g'ri tugma"
        if f"{chat_id}:{mid}" in (self._ig(t).get("launched") or []):
            return "Bu reklama allaqachon yoqilgan"
        self._mark(chat_id, mid, {"inline_keyboard": [[{"text": "⏳ Yoqilmoqda…", "callback_data": "noop"}]]})
        try:
            res = self.ig_launch(t, media_id, daily_f, days_i, "qamrov" if goal == "q" else "faollik", audience,
                                 key=f"{chat_id}:{mid}")
        except (igmod.MetaError, OSError) as e:
            self._mark(chat_id, mid, {"inline_keyboard": [[{"text": "❌ Yoqilmadi", "callback_data": "noop"}]]})
            self.notify(t.owner_id, f"❌ Reklama yoqilmadi: {e}")
            return "Xato"
        self._mark(chat_id, mid, {"inline_keyboard": [
            [{"text": "✅ Yoqildi", "callback_data": "noop"}],
            [{"text": "⏸ To'xtatish", "callback_data": f"ig:stop:{res['campaign_id']}"}]]})
        self.notify(t.owner_id, f"🚀 Reklama yoqildi (kampaniya {res['campaign_id']}). Meta tekshiruvidan "
                                "o'tgach ko'rsatila boshlaydi. Natijalar: /target holat")
        return "Reklama yoqildi 🚀"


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
