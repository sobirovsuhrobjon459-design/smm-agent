"""Kanal post'lari ostidagi izohlarga (kanalga ulangan muhokama guruhi) Claude orqali javob berish.

Telegram'da kanal post'i muhokama guruhiga avtomatik ko'chiriladi (is_automatic_forward), izohlar esa
shu ko'chirilgan xabarga javob bo'lib keladi. Bot quyidagilarga javob beradi:
  - post'ning o'ziga yozilgan izohga;
  - botning o'z javobiga qaytarilgan javobga (suhbat davom etsa).
Odamlar o'zaro yozishgan gaplarga, admin (kanal egasi) izohlariga va botlarga javob bermaydi.
"""
import logging
import re
import threading
import time
from collections import OrderedDict

from . import history, settings, store, writer
from .telegram_api import TelegramError

log = logging.getLogger("smm-agent")

# Claude'ga yubormasdan o'tkazib yuboriladigan qisqa izohlar ("rahmat", "zo'r", "+" va h.k.)
SHORT_THANKS = re.compile(
    r"^\W*(katta\s+)?(rahmat|raxmat|rahmet|tashakkur|spasibo|спасибо|thanks?( you)?|zo'?r|zor|super|ajoyib|"
    r"ok|okey|ha|xa|yo'?q|\+|\++)(\s+(ustoz|aka|opa|domla))?\W*$", re.I)
USER_LIMIT = 6        # bitta odamga ...
USER_WINDOW = 3600    # ... shuncha soniya ichida eng ko'pi bilan shuncha javob
THREADS_KEPT = 300    # xotirada saqlanadigan post (muhokama) soni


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
        base = f"https://t.me/c/{str(chat.get('id', '')).removeprefix('-100')}/{mid}"
    return base + (f"?thread={thread}" if thread else "")


class Commenter:
    def __init__(self, tg, admin_id: int, channel_id: str, bot_id: int, ai=None, clock=time.time, db=None,
                 cfg=None):
        self.tg = tg
        self.admin = admin_id
        self.channel = str(channel_id).strip()
        self.bot_id = bot_id
        self.ai = ai  # testlar uchun soxta Claude mijozi
        self.clock = clock
        self.db = db or store.get()  # javoblar jurnali
        self.cfg = cfg or settings.get()  # panel sozlamalari
        self.threads: OrderedDict[int, dict] = OrderedDict()  # muhokama (post) → post mazmuni
        self.lock = threading.Lock()
        self.warned_day = None
        self.users: dict[int, list[float]] = {}

    # --- post'ni aniqlash va mazmunini bilish ---
    def _ours(self, chat: dict | None) -> bool:
        if not chat:
            return False
        if self.channel.startswith("@"):
            return ("@" + (chat.get("username") or "")).lower() == self.channel.lower()
        return str(chat.get("id")) == self.channel

    def is_post(self, m: dict) -> bool:
        """Kanal post'ining muhokama guruhidagi nusxasimi."""
        if not m or not m.get("is_automatic_forward"):
            return False
        origin = m.get("forward_origin") or {}
        return self._ours(origin.get("chat") or m.get("sender_chat") or m.get("forward_from_chat"))

    def _context(self, root: dict) -> dict:
        origin = root.get("forward_origin") or {}
        channel_mid = origin.get("message_id") or root.get("forward_from_message_id")
        entry = history.find(channel_mid) if channel_mid else None
        details = (entry or {}).get("details")
        text = root.get("text") or root.get("caption") or ""
        if root.get("poll"):
            p = root["poll"]
            opts = "\n".join(f"{'ABCDEFGHIJ'[i]}) {o['text']}" for i, o in enumerate(p.get("options", [])[:10]))
            text = (text + "\n\n" if text else "") + f"So'rovnoma: {p.get('question', '')}\n{opts}"
        # Rasmli post mazmuni tarixda bo'lmasa, Claude rasmning o'zini ko'radi.
        photo = _pick_photo(root.get("photo") or []) if not details else None
        return {"text": text, "details": details, "photo": photo}

    def _remember(self, root: dict) -> dict:
        ctx = self._context(root)
        with self.lock:
            self.threads[root["message_id"]] = ctx
            self.threads.move_to_end(root["message_id"])
            while len(self.threads) > THREADS_KEPT:
                self.threads.popitem(last=False)
        return ctx

    # --- xarajat chegaralari ---
    def _allow(self, user_id: int, limit: int) -> bool:
        now = self.clock()
        try:
            used = self.db.replies_today()["total"]  # bugun Claude'ga yuborilgan izohlar (bazada saqlanadi)
        except Exception:
            log.exception("Bazadan bugungi hisob o'qilmadi")  # baza ishlamasa ham bot javob beraveradi
            used = 0
        with self.lock:
            if used >= limit:
                warn = self.warned_day != history.today()
                self.warned_day = history.today()
                allowed = False
            else:
                warn = False
                recent = [t for t in self.users.get(user_id, []) if now - t < USER_WINDOW]
                allowed = len(recent) < USER_LIMIT
                self.users[user_id] = recent + ([now] if allowed else [])
        if warn:
            self._notify(f"ℹ️ Bugungi izohlar chegarasi ({limit} ta) tugadi, ertagacha izohlarga javob berilmaydi. "
                         "Chegarani paneldagi Sozlamalar bo'limida o'zgartirasiz.")
        return allowed

    def _notify(self, text: str) -> None:
        try:
            self.tg.call("sendMessage", chat_id=self.admin, text=text[:4096], link_preview_options={"is_disabled": True})
        except TelegramError:
            log.exception("Adminga xabar yuborilmadi")

    # --- asosiy ish ---
    def handle(self, msg: dict) -> str | None:
        """Guruh xabarini qayta ishlaydi. Natija (testlar va log uchun): root/skip/limit/replied/silent/None."""
        chat = msg.get("chat") or {}
        if chat.get("type") not in ("group", "supergroup"):
            return None
        if self.is_post(msg):
            self._remember(msg)
            return "root"
        user = msg.get("from") or {}
        if user.get("is_bot") or msg.get("sender_chat") or user.get("id") == self.admin:
            return None

        reply = msg.get("reply_to_message") or {}
        thread = msg.get("message_thread_id")
        previous = None
        if self.is_post(reply):
            ctx = self._remember(reply)
        elif (reply.get("from") or {}).get("id") == self.bot_id:
            with self.lock:
                ctx = dict(self.threads.get(thread) or {})
            previous = reply.get("text") or reply.get("caption") or ""
        else:
            return None  # odamlar o'zaro gaplashyapti yoki post'ga aloqasiz xabar

        text = (msg.get("text") or msg.get("caption") or "").strip()
        photo = _pick_photo(msg.get("photo") or [])
        if not photo and (not re.search(r"\w\w", text) or SHORT_THANKS.match(text)):
            return "skip"
        cfg = self.cfg.get()
        if not cfg["replies"]:
            return "off"  # panelda izohlarga javob o'chirilgan
        if not self._allow(user.get("id"), cfg["reply_limit"]):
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
            answer = writer.reply_comment(text, post=ctx.get("text", ""), details=ctx.get("details"),
                                          previous=previous, author=author, images=images, client=self.ai)
            reply_text = (answer.get("text") or "").strip()
            entry["answer"] = reply_text
            if answer.get("escalate"):
                entry["status"] = "escalated"
                self._notify(f"❓ Izohga sizning javobingiz kerak ({author or 'o‘quvchi'}):\n\n"
                             f"«{text[:500] or '(rasm)'}»\n\n{link}")
            if answer.get("reply") and reply_text:
                self.tg.send_html(chat["id"], reply_text, reply_to=msg["message_id"])
                entry["status"] = "escalated" if answer.get("escalate") else "replied"
                return "replied"
            entry["status"] = entry["status"] if answer.get("escalate") else "silent"
            return "silent"
        finally:
            self._log(entry)

    def _log(self, entry: dict) -> None:
        try:
            self.db.log_reply(entry)
        except Exception:
            log.exception("Izoh jurnalga yozilmadi")
