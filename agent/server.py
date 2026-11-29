"""Doimiy ishlaydigan server (Render): Telegram webhook orqali izohlarga va admin buyruqlariga darhol javob beradi.

Ishga tushirish: python -m agent.server
Kerakli muhit o'zgaruvchilari: TELEGRAM_BOT_TOKEN, TELEGRAM_CHANNEL_ID, TELEGRAM_ADMIN_ID, ANTHROPIC_API_KEY.
Render PORT va RENDER_EXTERNAL_URL ni o'zi beradi; server ishga tushganda webhook'ni o'zi o'rnatadi.
"""
import hmac
import json
import logging
import os
import threading
import time
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from . import config
from .bot import make_bot
from .comments import Commenter

log = logging.getLogger("smm-agent")
WEBHOOK_PATH = "/telegram"
MAX_BODY = 1_000_000


class App:
    """Update'larni navbatga qo'yadi: Telegram'ga darhol "ok" qaytadi, ish esa fonda bajariladi."""

    def __init__(self, bot, commenter, admin_workers: int = 1, comment_workers: int = 4):
        self.bot = bot
        self.commenter = commenter
        self.admin_jobs = ThreadPoolExecutor(admin_workers, thread_name_prefix="admin")
        self.comment_jobs = ThreadPoolExecutor(comment_workers, thread_name_prefix="izoh")
        self.seen: OrderedDict[int, bool] = OrderedDict()
        self.lock = threading.Lock()
        self.last_comment_warn = 0.0

    def dispatch(self, update: dict):
        uid = update.get("update_id")
        with self.lock:
            if uid in self.seen:  # Telegram javobni kutmay qayta yuborgan bo'lsa
                return None
            self.seen[uid] = True
            while len(self.seen) > 2000:
                self.seen.popitem(last=False)
        msg = update.get("message") or {}
        if msg.get("chat", {}).get("type") in ("group", "supergroup"):
            return self.comment_jobs.submit(self._run, self.commenter.handle, msg, True)
        return self.admin_jobs.submit(self._run, self.bot.handle, update, False)

    def _run(self, fn, arg, is_comment: bool) -> None:
        try:
            fn(arg)
        except Exception as e:
            log.exception("Update qayta ishlanmadi")
            if is_comment:  # izoh xatolari ko'p bo'lsa, adminni har biri bilan bezovta qilmaymiz
                now = time.monotonic()
                with self.lock:
                    if now - self.last_comment_warn < 600:
                        return
                    self.last_comment_warn = now
            self.bot.notify(f"⚠️ {'Izohga javob berishda ' if is_comment else ''}xatolik: {str(e)[:300]}")


def make_handler(app: App, secret: str):
    secret_b = secret.encode()

    class Handler(BaseHTTPRequestHandler):
        def _send(self, code: int, body: bytes = b"ok") -> None:
            self.send_response(code)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):  # Render sog'liq tekshiruvi
            self._send(200, b"ok")

        def do_HEAD(self):
            self.send_response(200)
            self.end_headers()

        def do_POST(self):
            token = self.headers.get("X-Telegram-Bot-Api-Secret-Token", "").encode("utf-8", "replace")
            if self.path != WEBHOOK_PATH or not hmac.compare_digest(token, secret_b):
                return self._send(403, b"forbidden")
            length = int(self.headers.get("Content-Length") or 0)
            if length > MAX_BODY:
                return self._send(413, b"too large")
            try:
                update = json.loads(self.rfile.read(length) or b"{}")
            except ValueError:
                return self._send(400, b"bad json")
            if isinstance(update, dict):
                app.dispatch(update)
            self._send(200)

        def log_message(self, fmt, *args):  # har bir so'rovni logga yozmaymiz
            pass

    return Handler


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(threadName)s %(message)s")
    bot = make_bot()
    me = bot.tg.call("getMe")
    app = App(bot, Commenter(bot.tg, bot.admin, bot.channel, me["id"]))
    secret = config.webhook_secret()

    port = int(os.environ.get("PORT", "8080"))
    httpd = ThreadingHTTPServer(("0.0.0.0", port), make_handler(app, secret))
    worker = threading.Thread(target=httpd.serve_forever, name="http", daemon=True)
    worker.start()
    log.info("Server %d-portda ishlayapti (@%s)", port, me.get("username"))

    url = config.public_url()
    if url:
        bot.tg.call("setWebhook", url=url.rstrip("/") + WEBHOOK_PATH, secret_token=secret,
                    allowed_updates=["message", "callback_query"], max_connections=20)
        log.info("Webhook o'rnatildi: %s%s", url.rstrip("/"), WEBHOOK_PATH)
    else:
        log.warning("PUBLIC_URL (yoki RENDER_EXTERNAL_URL) yo'q: webhook o'rnatilmadi")
    worker.join()


if __name__ == "__main__":
    main()
