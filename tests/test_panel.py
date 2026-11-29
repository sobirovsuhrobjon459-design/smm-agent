"""Mini App paneli: Telegram imzosi, API va sozlamalar."""
import hashlib
import hmac
import json
import threading
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from http.server import ThreadingHTTPServer
from urllib.parse import urlencode

import pytest

from agent import autopost, comments, config, history, server, store, webapp
from conftest import ADMIN, FakeAI, FakeTG

TOKEN = "123:ABC"


def sign(user_id=ADMIN, token=TOKEN, auth_date=None, tamper=False):
    fields = {"auth_date": str(auth_date or int(time.time())), "query_id": "AAH",
              "user": json.dumps({"id": user_id, "first_name": "Suhrob"})}
    check = "\n".join(f"{k}={v}" for k, v in sorted(fields.items()))
    secret = hmac.new(b"WebAppData", token.encode(), hashlib.sha256).digest()
    fields["hash"] = hmac.new(secret, check.encode(), hashlib.sha256).hexdigest()
    if tamper:
        fields["user"] = json.dumps({"id": 999})
    return urlencode(fields)


def test_init_data_signature():
    assert webapp.verify_init_data(sign(), TOKEN)["id"] == ADMIN
    assert webapp.verify_init_data(sign(tamper=True), TOKEN) is None
    assert webapp.verify_init_data(sign(token="boshqa"), TOKEN) is None
    assert webapp.verify_init_data(sign(auth_date=int(time.time()) - 2 * 86400), TOKEN) is None
    assert webapp.verify_init_data("", TOKEN) is None and webapp.verify_init_data("%%%", TOKEN) is None


def test_next_post_time():
    tz = config.TZ
    assert webapp.next_post_time(datetime(2026, 11, 29, 9, 0, tzinfo=tz)) == "bugun 13:05"
    assert webapp.next_post_time(datetime(2026, 11, 29, 22, 0, tzinfo=tz)) == "ertaga 08:05"


def test_settings_are_validated():
    db = store.MemoryStore()
    s = db.update_settings({"auto_posts": False, "reply_limit": "50", "plan": ["test", "xato", "post"],
                            "replies": "ha", "boshqa": 1})
    assert s["auto_posts"] is False and s["reply_limit"] == 50 and s["plan"] == ["test", "post"]
    assert s["replies"] is True  # "ha" bool emas, standart qiymat qoladi
    assert db.update_settings({"reply_limit": 99999})["reply_limit"] == 5000


class Bot:
    def __init__(self):
        self.calls, self.notes, self.admin = [], [], ADMIN

    def auto_post(self, kind):
        self.calls.append(("auto_post", kind))

    def send_draft(self, topic):
        self.calls.append(("draft", topic))

    def notify(self, text):
        self.notes.append(text)


def test_panel_summary_and_actions():
    db = store.get()
    history.add("Bugungi masala", auto=True, kind="post", mids=[85])
    db.log_reply({"user": "Ali", "comment": "Kurs narxi?", "status": "escalated", "answer": "Ustoz javob beradi"})
    db.log_reply({"user": "Vali", "comment": "x=?", "status": "replied", "answer": "x=4"})
    bot, jobs = Bot(), ThreadPoolExecutor(1)
    panel = webapp.Panel(bot, jobs, db=db)

    code, s = panel.handle("GET", "/api/summary", None)
    assert code == 200 and s["today"]["posts"] == 1 and s["today"]["replies"]["total"] == 2
    assert s["posts"][0]["link"] == "https://t.me/kanal/85" and s["channel"] == "https://t.me/kanal"
    assert [r["user"] for r in s["waiting"]] == ["Ali"] and s["replies"][0]["user"] == "Vali"
    assert s["db"] == {"persistent": False, "error": None}

    assert panel.handle("POST", "/api/post", {"kind": "test"})[0] == 200
    assert panel.handle("POST", "/api/post", {"kind": "video"})[0] == 400
    assert panel.handle("POST", "/api/draft", {"topic": "  logarifm  "})[0] == 200
    assert panel.handle("GET", "/api/yoq", None)[0] == 404
    jobs.shutdown(wait=True)
    assert bot.calls == [("auto_post", "test"), ("draft", "logarifm")]

    assert panel.handle("POST", "/api/settings", {"replies": False})[1]["settings"]["replies"] is False


def test_replies_off_and_limit_come_from_panel_settings():
    db = store.get()
    tg, ai = FakeTG(), FakeAI()
    c = comments.Commenter(tg, ADMIN, "@kanal", 42, ai=ai, db=db)
    root = {"message_id": 10, "chat": {"id": -1, "type": "supergroup"}, "is_automatic_forward": True,
            "sender_chat": {"username": "kanal"}, "text": "Masala"}

    def msg(i):
        return {"message_id": 20 + i, "chat": {"id": -1, "type": "supergroup"}, "from": {"id": 100 + i},
                "text": "savol bor", "reply_to_message": root}

    db.update_settings({"replies": False})
    assert c.handle(msg(0)) == "off" and not ai.prompts
    db.update_settings({"replies": True, "reply_limit": 1})
    assert c.handle(msg(1)) == "replied" and c.handle(msg(2)) == "limit"
    logged, = db.replies()
    assert logged["status"] == "replied" and logged["comment"] == "savol bor" and logged["answer"] == "<b>Javob</b>"


def test_autopost_respects_panel_switch(monkeypatch):
    store.get().update_settings({"auto_posts": False})
    monkeypatch.setattr(autopost, "make_bot", lambda: pytest.fail("bot yaratilmasligi kerak"))
    autopost.main()  # hech narsa chiqmaydi

    made = []
    monkeypatch.setenv("POST_KIND", "test")  # qo'lda ishga tushirilsa, baribir chiqadi
    monkeypatch.setattr(autopost, "make_bot", lambda: made.append(Bot()) or made[-1])
    autopost.main()
    assert made[0].calls == [("auto_post", "test")]


@pytest.fixture
def http():
    bot = Bot()
    app = server.App(bot, Bot())
    panel = webapp.Panel(bot, app.admin_jobs, db=store.get())
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.make_handler(app, "sir", panel=panel, token=TOKEN,
                                                                      admin_id=ADMIN))
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{httpd.server_port}"
    httpd.shutdown()


def call(url, init_data, body=None):
    req = urllib.request.Request(url, data=json.dumps(body).encode() if body is not None else None,
                                 headers={"X-Telegram-Init-Data": init_data, "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=5) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())


def test_http_panel_requires_admin_signature(http):
    page = urllib.request.urlopen(http + "/app", timeout=5).read().decode()
    assert "telegram-web-app.js" in page and "/api/summary" in page
    assert call(http + "/api/summary", "")[0] == 401
    assert call(http + "/api/summary", sign(user_id=999))[0] == 401
    code, data = call(http + "/api/summary", sign())
    assert code == 200 and "settings" in data
    code, data = call(http + "/api/settings", sign(), {"reply_limit": 10})
    assert code == 200 and data["settings"]["reply_limit"] == 10
