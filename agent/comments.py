"""Kanal post'lari ostidagi izohlarga (kanalga ulangan muhokama guruhi) Claude orqali javob berish.

Ko'p mijozli: guruh qaysi mijozning kanaliga ulangani bazadan topiladi. Bot javob beradi:
  - post'ning o'ziga yozilgan izohga;
  - botning o'z javobiga qaytarilgan javobga (suhbat davom etsa).
Odamlar o'zaro yozishgan gaplarga, kanal egasining izohlariga va botlarga javob bermaydi.
"""
import logging
import re
import threading
import time
from collections import OrderedDict

from . import billing, writer
from .db import DB, Tenant, local_day
from .telegram_api import TelegramError

log = logging.getLogger("smm-agent")

SHORT_THANKS = re.compile(
    r"^\W*(katta\s+)?(rahmat|raxmat|rahmet|tashakkur|spasibo|спасибо|thanks?( you)?|zo'?r|zor|super|ajoyib|"
    r"ok|okey|ha|xa|yo'?q|\+|\++)(\s+(ustoz|aka|opa|domla))?\W*$", re.I)
USER_LIMIT = 6        # bitta odamga ...
USER_WINDOW = 3600    # ... shuncha soniya ichida eng ko'pi bilan shuncha javob
THREADS_KEPT = 1000   # xotirada saqlanadigan post (muhokama) soni


def _pick_photo(sizes: list[dict]) -> dict | None:
    """Claude uchun yetarli, lekin ortiqcha katta bo'lmagan rasm o'lchamini tanlaydi."""
    if not sizes:
        return None
    fit = [p for p in sizes if max(p.get("width", 0), p.get("height", 0)) <= 1600]
    return (fit or sizes[:1])[-1]


def comment_link(chat: dict, mid: int, thread: int | None = None) -> str:
    if chat.get("username"):
        base = f"https://t.me/{chat['username']}/{mid}"
    else:
        cid = str(chat.get("id", ""))
        base = f"https://t.me/c/{cid[4:] if cid.startswith('-100') else cid.lstrip('-')}/{mid}"
    return base + (f"?thread={thread}" if thread else "")


class Commenter:
    def __init__(self, bot, db: DB, bot_id: int, clock=time.time):
        self.bot = bot  # brend konteksti va xabar yuborish uchun
        self.tg = bot.tg
        self.db = db
        self.bot_id = bot_id
        self.ai = bot.ai
        self.clock = clock
        self.threads: OrderedDict[tuple[int, int], dict] = OrderedDict()  # (guruh, muhokama) → post mazmuni
        self.lock = threading.Lock()
        self.warned: dict[int, str] = {}  # mijoz → chegara haqida ogohlantirilgan kun
        self.users: dict[tuple[int, int], list[float]] = {}

    # --- mijoz va post'ni aniqlash ---
    @staticmethod
    def _post_channel(m: dict) -> int | None:
        """Xabar kanal post'ining guruhdagi nusxasi bo'lsa, kanal ID'si."""
        if not m or not m.get("is_automatic_forward"):
            return None
        chat = (m.get("forward_origin") or {}).get("chat") or m.get("sender_chat") or m.get("forward_from_chat") or {}
        return chat.get("id")

    def _tenant(self, msg: dict) -> Tenant | None:
        t = self.db.tenant_by_group(msg["chat"]["id"])
        if t:
            return t
        # Guruh hali bog'lanmagan bo'lsa (bot guruhga oldinroq qo'shilgan): kanal post'i orqali topamiz.
        for m in (msg, msg.get("reply_to_message") or {}):
            cid = self._post_channel(m)
            if cid:
                t = self.db.tenant_by_channel(cid)
                if t and not t.removed:
                    return self.db.update_tenant(t.id, group_id=msg["chat"]["id"])
        return None

    def _context(self, t: Tenant, root: dict) -> dict:
        origin = root.get("forward_origin") or {}
        channel_mid = origin.get("message_id") or root.get("forward_from_message_id")
        post = self.db.post_by_mid(t.id, channel_mid) if channel_mid else None
        details = post.details if post and post.details else None
        text = root.get("text") or root.get("caption") or ""
        if root.get("poll"):
            p = root["poll"]
            opts = "\n".join(f"{'ABCDEFGHIJ'[i]}) {o['text']}" for i, o in enumerate(p.get("options", [])[:10]))
            text = (text + "\n\n" if text else "") + f"So'rovnoma: {p.get('question', '')}\n{opts}"
        photo = _pick_photo(root.get("photo") or []) if not details else None
        return {"text": text, "details": details, "photo": photo}

    def _remember(self, t: Tenant, root: dict) -> dict:
        ctx = self._context(t, root)
        key = (root["chat"]["id"], root["message_id"])
        with self.lock:
            self.threads[key] = ctx
            self.threads.move_to_end(key)
            while len(self.threads) > THREADS_KEPT:
                self.threads.popitem(last=False)
        return ctx

    # --- xarajat chegaralari ---
    def _allow(self, t: Tenant, user_id: int, limit: int) -> bool:
        now = self.clock()
        try:
            used = self.db.replies_today(t.id)["total"]
        except Exception:
            log.exception("Bazadan bugungi hisob o'qilmadi")
            used = 0
        today = local_day()
        with self.lock:
            if used >= limit:
                warn = self.warned.get(t.id) != today
                self.warned[t.id] = today
                allowed = False
            else:
                warn = False
                key = (t.id, user_id)
                recent = [x for x in self.users.get(key, []) if now - x < USER_WINDOW]
                allowed = len(recent) < USER_LIMIT
                self.users[key] = recent + ([now] if allowed else [])
        if warn:
            self.bot.notify(t.owner_id, f"ℹ️ Bugungi izohlar chegarasi ({limit} ta) tugadi, ertagacha izohlarga "
                                        "javob berilmaydi. Chegarani panel → Sozlamalar'da o'zgartirasiz.")
        return allowed

    # --- asosiy ish ---
    def handle(self, msg: dict) -> str | None:
        """Guruh xabarini qayta ishlaydi. Natija (testlar va log uchun): root/skip/off/limit/replied/silent/None."""
        chat = msg.get("chat") or {}
        if chat.get("type") not in ("group", "supergroup"):
            return None
        t = self._tenant(msg)
        if not t or not t.is_active():
            return None
        if self._post_channel(msg) == t.channel_id:
            self._remember(t, msg)
            return "root"
        user = msg.get("from") or {}
        if user.get("is_bot") or msg.get("sender_chat") or user.get("id") == t.owner_id:
            return None

        reply = msg.get("reply_to_message") or {}
        thread = msg.get("message_thread_id")
        previous = None
        if self._post_channel(reply) == t.channel_id:
            ctx = self._remember(t, reply)
        elif (reply.get("from") or {}).get("id") == self.bot_id:
            with self.lock:
                ctx = dict(self.threads.get((chat["id"], thread)) or {})
            previous = reply.get("text") or reply.get("caption") or ""
        else:
            return None  # odamlar o'zaro gaplashyapti yoki post'ga aloqasiz xabar

        text = (msg.get("text") or msg.get("caption") or "").strip()
        photo = _pick_photo(msg.get("photo") or [])
        if not photo and (not re.search(r"\w\w", text) or SHORT_THANKS.match(text)):
            return "skip"
        cfg = billing.effective(self.db, t)
        if not cfg["replies"]:
            return "off"
        if not self._allow(t, user.get("id"), cfg["reply_limit"]):
            return "limit"

        images = []
        for label, ph in (("Post rasmi", ctx.get("photo")), ("Izohdagi rasm", photo)):
            if ph:
                try:
                    images.append((label, self.tg.download(ph["file_id"])))
                except Exception:
                    log.exception("Rasm yuklab olinmadi")
        try:
            self.tg.call("sendChatAction", chat_id=chat["id"], action="typing", message_thread_id=thread)
        except TelegramError:
            pass

        author = " ".join(x for x in (user.get("first_name"), user.get("last_name")) if x)
        link = comment_link(chat, msg["message_id"], thread)
        entry = {"user": author, "comment": text[:500], "photo": bool(photo), "link": link,
                 "post": " ".join((ctx.get("text") or "").split())[:120], "answer": "", "status": "error"}
        try:
            with self.bot.using(t):
                answer = writer.reply_comment(text, post=ctx.get("text", ""), details=ctx.get("details"),
                                              previous=previous, author=author, images=images, client=self.ai)
            reply_text = (answer.get("text") or "").strip()
            entry["answer"] = reply_text
            entry["status"] = "escalated" if answer.get("escalate") else "silent"
            if answer.get("escalate"):
                self.bot.notify(t.owner_id, f"❓ Izohga sizning javobingiz kerak ({author or 'o‘quvchi'}):\n\n"
                                            f"«{text[:500] or '(rasm)'}»\n\n{link}")
            if answer.get("reply") and reply_text:
                self.bot.send_rich(t, chat["id"], reply_text, reply_to=msg["message_id"])
                if not answer.get("escalate"):
                    entry["status"] = "replied"
                return "replied"
            return "silent"
        finally:
            try:
                self.db.log_reply(t.id, entry)
            except Exception:
                log.exception("Izoh jurnalga yozilmadi")
