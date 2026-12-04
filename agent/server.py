"""Doimiy ishlaydigan server (Render): Telegram webhook, rejalashtiruvchi va Mini App paneli.

Ishga tushirish: python -m agent.server
Kerakli muhit o'zgaruvchilari: TELEGRAM_BOT_TOKEN, TELEGRAM_ADMIN_ID (platforma egasi), ANTHROPIC_API_KEY,
DATABASE_URL (Postgres). Render PORT va RENDER_EXTERNAL_URL ni o'zi beradi.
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

from . import billing, config, db as dbmod, images, migrate, webapp
from . import bot as botmod
from .bot import Bot
from .comments import Commenter
from .scheduler import Scheduler
from .telegram_api import Telegram

log = logging.getLogger("smm-agent")
WEBHOOK_PATH = "/telegram"
MAX_BODY = 1_000_000
UPDATES = ["message", "callback_query", "my_chat_member"]

# Render'ning bepul tarifi 15 daqiqa so'rov kelmasa serverni uxlatadi: keyingi kirish ~1 daqiqa
# cho'ziladi, bot va panel ham kutib qoladi. Server o'z manzilini har 10 daqiqada so'rab, uyg'oq
# turadi (Chittak'dagi kabi). Starter tarifda bu shart emas, lekin zarari ham yo'q.
KEEP_AWAKE_SECONDS = 600


def keep_awake(url: str, interval: float = KEEP_AWAKE_SECONDS, stop: threading.Event | None = None, get=None) -> None:
    if not url:
        return
    if get is None:
        import requests
        get = requests.get
    stop = stop or threading.Event()
    while not stop.wait(interval):
        try:
            get(url.rstrip("/") + "/", timeout=20)
        except Exception:
            log.warning("Uyg'oq tutish so'rovi o'tmadi", exc_info=True)


def _sender(update: dict) -> int | None:
    for key in ("message", "callback_query", "my_chat_member"):
        if key in update:
            return (update[key].get("from") or {}).get("id")
    return None


class App:
    """Update'larni navbatga qo'yadi: Telegram'ga darhol "ok" qaytadi, ish esa fonda bajariladi."""

    def __init__(self, bot, commenter, user_workers: int = 4, comment_workers: int = 4, post_workers: int = 3):
        self.bot = bot
        self.commenter = commenter
        self.user_jobs = ThreadPoolExecutor(user_workers, thread_name_prefix="foydalanuvchi")
        self.comment_jobs = ThreadPoolExecutor(comment_workers, thread_name_prefix="izoh")
        self.post_jobs = ThreadPoolExecutor(post_workers, thread_name_prefix="post")
        self.seen: OrderedDict[int, bool] = OrderedDict()
        self.lock = threading.Lock()
        # -inf: server endi ishga tushgan bo'lsa ham birinchi xato adminga albatta yetib boradi
        # (time.monotonic() kompyuter yoqilganidan beri sanaladi va 600 dan kichik bo'lishi mumkin)
        self.last_comment_warn = float("-inf")

    def dispatch(self, update: dict):
        uid = update.get("update_id")
        with self.lock:
            if uid in self.seen:  # Telegram javobni kutmay qayta yuborgan bo'lsa
                return None
            self.seen[uid] = True
            while len(self.seen) > 5000:
                self.seen.popitem(last=False)
        msg = update.get("message") or {}
        if msg.get("chat", {}).get("type") in ("group", "supergroup"):
            return self.comment_jobs.submit(self._run, self.commenter.handle, msg, None)
        return self.user_jobs.submit(self._run, self.bot.handle, update, _sender(update))

    def _run(self, fn, arg, user_id: int | None) -> None:
        try:
            fn(arg)
        except Exception as e:
            log.exception("Update qayta ishlanmadi")
            if user_id:  # foydalanuvchi buyrug'i: xatoni o'ziga aytamiz
                self.bot.notify(user_id, f"⚠️ Xatolik yuz berdi, birozdan keyin qayta urinib ko'ring. ({str(e)[:150]})")
                return
            now = time.monotonic()  # izoh xatolari ko'p bo'lsa, platforma egasini har biri bilan bezovta qilmaymiz
            with self.lock:
                if now - self.last_comment_warn < 600:
                    return
                self.last_comment_warn = now
            self.bot.notify(self.bot.admin, f"⚠️ Izohga javob berishda xatolik: {str(e)[:300]}")


def make_handler(app: App, secret: str, panel=None, token: str = "", payme=None):
    secret_b = secret.encode()

    class Handler(BaseHTTPRequestHandler):
        def _send(self, code: int, body: bytes = b"ok", ctype: str = "text/plain; charset=utf-8") -> None:
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _json(self, code: int, data: dict) -> None:
            self._send(code, json.dumps(data, ensure_ascii=False).encode(), "application/json; charset=utf-8")

        def _body(self):
            length = int(self.headers.get("Content-Length") or 0)
            if length > MAX_BODY:
                raise ValueError("too large")
            return json.loads(self.rfile.read(length) or b"{}")

        def _route(self) -> str:
            return self.path.split("?", 1)[0]

        def do_GET(self):
            path = self._route()
            if path == "/app" and panel:
                return self._send(200, (webapp.STATIC / "panel.html").read_bytes(), "text/html; charset=utf-8")
            if path.startswith("/api/"):
                return self._api("GET", path, None)
            if path.startswith("/theme/") and path.endswith(".png"):  # dizayn namunasi (ochiq, maxfiy emas)
                try:
                    return self._send(200, images.preview_png(path[7:-4]), "image/png")
                except images.RenderError:
                    return self._send(404, b"not found")
            self._send(200, b"ok")  # sog'liq tekshiruvi (va serverni uyg'otish)

        def do_HEAD(self):
            self.send_response(200)
            self.end_headers()

        def do_POST(self):
            path = self._route()
            if path.startswith("/api/"):
                try:
                    body = self._body()
                except ValueError:
                    return self._json(400, {"error": "bad json"})
                return self._api("POST", path, body if isinstance(body, dict) else {})
            if path == "/payme" and payme:
                try:
                    body = self._body()
                except ValueError:
                    return self._json(200, billing._err(None, -32700))
                return self._json(200, payme.handle(body, self.headers.get("Authorization", "")))
            got = self.headers.get("X-Telegram-Bot-Api-Secret-Token", "").encode("utf-8", "replace")
            if path != WEBHOOK_PATH or not hmac.compare_digest(got, secret_b):
                return self._send(403, b"forbidden")
            try:
                update = self._body()
            except ValueError:
                return self._send(400, b"bad json")
            if isinstance(update, dict):
                app.dispatch(update)
            self._send(200)

        def _api(self, method: str, path: str, body) -> None:
            if not panel:
                return self._json(404, {"error": "panel yo'q"})
            user = webapp.verify_init_data(self.headers.get("X-Telegram-Init-Data", ""), token)
            if not user:
                return self._json(401, {"error": "Panelni Telegram'dagi bot orqali oching"})
            try:
                code, data = panel.handle(user["id"], method, path, body, self.headers.get("X-Channel"))
            except Exception as e:
                log.exception("Panel so'rovi bajarilmadi")
                code, data = 500, {"error": str(e)[:300]}
            self._json(code, data)

        def log_message(self, fmt, *args):  # har bir so'rovni logga yozmaymiz
            pass

    return Handler


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(threadName)s %(message)s")
    token = config.telegram_token()
    tg = Telegram(token)
    me = tg.call("getMe")
    database = dbmod.get()
    url = config.public_url().rstrip("/")
    bot = Bot(tg, database, config.admin_id(), username=me.get("username", ""), public_url=url)
    migrate.bootstrap(tg, database, bot.admin)

    app = App(bot, Commenter(bot, database, me["id"]))
    panel = webapp.Panel(bot, database, app.post_jobs)
    secret = config.webhook_secret()
    port = int(os.environ.get("PORT", "8080"))
    payme = billing.Payme(database, notify=lambda chat, text: bot.notify(bot.admin if chat == "admin" else chat, text))
    httpd = ThreadingHTTPServer(("0.0.0.0", port), make_handler(app, secret, panel=panel, token=token, payme=payme))
    worker = threading.Thread(target=httpd.serve_forever, name="http", daemon=True)
    worker.start()
    log.info("Server %d-portda ishlayapti (@%s)", port, me.get("username"))

    sched = Scheduler(bot, database, app.post_jobs)
    threading.Thread(target=sched.run_forever, name="jadval", daemon=True).start()
    threading.Thread(target=keep_awake, args=(url,), name="uygoq", daemon=True).start()

    try:  # "/" yozilganda chiqadigan buyruqlar menyusi
        botmod.setup_commands(tg, bot.admin)
    except Exception:
        log.exception("Buyruqlar menyusi o'rnatilmadi")
    if url:
        tg.call("setWebhook", url=url + WEBHOOK_PATH, secret_token=secret, allowed_updates=UPDATES,
                max_connections=40)
        log.info("Webhook o'rnatildi: %s%s", url, WEBHOOK_PATH)
        try:  # barcha chatlarda "Panel" tugmasi
            tg.call("setChatMenuButton", menu_button={"type": "web_app", "text": "Panel",
                                                      "web_app": {"url": url + "/app"}})
        except Exception:
            log.exception("Panel tugmasi o'rnatilmadi")
    else:
        log.warning("PUBLIC_URL (yoki RENDER_EXTERNAL_URL) yo'q: webhook o'rnatilmadi")
    worker.join()


if __name__ == "__main__":
    main()
