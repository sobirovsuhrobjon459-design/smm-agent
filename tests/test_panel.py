"""Mini App paneli: Telegram imzosi, API, jadval va qadalgan xabardagi sozlamalar."""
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

from agent import autopost, comments, config, history, server, settings, store, webapp
from agent.telegram_api import TelegramError
from conftest import ADMIN, FakeAI, FakeTG

TOKEN = "123:ABC"
TZ = config.TZ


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
    sched = [{"time": "13:05", "kind": "test"}, {"time": "08:05", "kind": "post"}]
    assert webapp.next_post_time(sched, datetime(2026, 11, 29, 9, 0, tzinfo=TZ)) == "bugun 13:05"
    assert webapp.next_post_time(sched, datetime(2026, 11, 29, 22, 0, tzinfo=TZ)) == "ertaga 08:05"
    assert webapp.next_post_time([], datetime(2026, 11, 29, 22, 0, tzinfo=TZ)) is None


def test_settings_are_validated():
    s = settings.clean({"auto_posts": False, "reply_limit": "50", "replies": "ha", "boshqa": 1,
                        "schedule": [{"time": "9:30", "kind": "test"}, {"time": "25:00", "kind": "post"},
                                     {"time": "07:00", "kind": "video"}, {"time": "09:30", "kind": "post"},
                                     {"time": "06:15", "kind": "post"}]})
    assert s == {"auto_posts": False, "reply_limit": 50,
                 "schedule": [{"time": "06:15", "kind": "post"}, {"time": "09:30", "kind": "post"}]}
    many = [{"time": f"{h:02d}:00", "kind": "post"} for h in range(12)]
    assert len(settings.clean({"schedule": many})["schedule"]) == settings.MAX_SLOTS
    assert settings.clean({"reply_limit": 99999})["reply_limit"] == 5000
    assert settings.defaults()["schedule"][0] == {"time": "08:05", "kind": "post"}


class PinTG(FakeTG):
    """Bot chatidagi qadalgan xabarni eslab qoladigan soxta Telegram."""

    def __init__(self, pinned=None, fail_get=False):
        super().__init__()
        self.pinned, self.fail_get, self.texts = pinned, fail_get, {}

    def call(self, method, **p):
        if method == "getChat":
            self.calls.append((method, p))
            if self.fail_get:
                raise TelegramError("network")
            return {"id": ADMIN, "pinned_message": self.pinned} if self.pinned else {"id": ADMIN}
        res = super().call(method, **p)
        if method == "sendMessage":
            self.texts[res["message_id"]] = p["text"]
        if method == "pinChatMessage":
            self.pinned = {"message_id": p["message_id"], "from": {"is_bot": True}, "text": self.texts[p["message_id"]]}
        if method == "editMessageText":
            self.pinned = {**self.pinned, "text": p["text"]}
        return res


def test_settings_live_in_pinned_message():
    tg = PinTG()
    s = settings.Settings(tg, ADMIN)
    assert s.get()["schedule"] == settings.default_schedule()
    s.update({"schedule": [{"time": "10:00", "kind": "test"}], "replies": False})
    assert tg.sent("pinChatMessage") and tg.pinned["text"].startswith(settings.MARKER)

    # Yangi jarayon (masalan, GitHub Actions) xuddi shu sozlamalarni o'qiydi
    fresh = settings.Settings(tg, ADMIN)
    got = fresh.get()
    assert got["schedule"] == [{"time": "10:00", "kind": "test"}] and got["replies"] is False
    fresh.update({"reply_limit": 7})
    assert len(tg.sent("pinChatMessage")) == 1 and tg.sent("editMessageText")  # o'sha xabar tahrirlanadi
    assert settings.Settings(tg, ADMIN).get()["reply_limit"] == 7


def test_settings_not_overwritten_when_telegram_unreachable():
    tg = PinTG(fail_get=True)
    s = settings.Settings(tg, ADMIN)
    assert s.get()["auto_posts"] is True  # standart qiymatlar bilan ishlayveradi
    with pytest.raises(RuntimeError):
        s.update({"auto_posts": False})
    assert not tg.sent("sendMessage")


def test_foreign_pinned_message_is_ignored():
    tg = PinTG(pinned={"message_id": 5, "from": {"is_bot": False}, "text": settings.MARKER + "\n{\"replies\": false}"})
    assert settings.Settings(tg, ADMIN).get()["replies"] is True


# --- jadval bo'yicha avtomatik post ---

SCHED = [{"time": "08:05", "kind": "post"}, {"time": "13:05", "kind": "test"}, {"time": "21:05", "kind": "post"}]


@pytest.mark.parametrize("hhmm,done,expected", [
    ("08:04", set(), None),           # hali vaqti kelmagan
    ("08:20", set(), "08:05"),
    ("08:20", {"08:05"}, None),       # bugun chiqib bo'lgan
    ("09:40", set(), None),           # 90 daqiqadan ko'p kechikkan: o'tkazib yuboriladi
    ("13:30", set(), "13:05"),
])
def test_due_slot(hhmm, done, expected):
    h, m = map(int, hhmm.split(":"))
    slot = autopost.due_slot(SCHED, datetime(2026, 11, 30, h, m, tzinfo=TZ), done)
    assert (slot["time"] if slot else None) == expected


class Bot:
    def __init__(self):
        self.calls, self.notes, self.admin = [], [], ADMIN

    def auto_post(self, kind, slot=None):
        self.calls.append(("auto_post", kind, slot))

    def send_draft(self, topic):
        self.calls.append(("draft", topic))

    def notify(self, text):
        self.notes.append(text)


def test_autopost_follows_panel_schedule(monkeypatch, tmp_path):
    settings.get().update({"schedule": [{"time": "00:00", "kind": "test"}]})
    monkeypatch.setattr(autopost, "find_due", lambda: {"time": "00:00", "kind": "test"})
    made = []
    import agent.bot
    monkeypatch.setattr(agent.bot, "make_bot", lambda: made.append(Bot()) or made[-1])
    autopost.main()
    assert made[0].calls == [("auto_post", "test", "00:00")]

    out = tmp_path / "out.txt"
    monkeypatch.setenv("GITHUB_OUTPUT", str(out))
    monkeypatch.setattr("sys.argv", ["autopost", "--check"])
    autopost.main()
    assert out.read_text() == "kind=test\nslot=00:00\n"


def test_autopost_off_in_panel_posts_nothing(monkeypatch):
    settings.get().update({"auto_posts": False})
    assert autopost.find_due() is None
    monkeypatch.setenv("POST_KIND", "post")  # qo'lda ishga tushirilsa, baribir chiqadi
    made = []
    import agent.bot
    monkeypatch.setattr(agent.bot, "make_bot", lambda: made.append(Bot()) or made[-1])
    autopost.main()
    assert made[0].calls == [("auto_post", "post", None)]


# --- panel API ---

def test_panel_summary_and_actions():
    db = store.get()
    history.add("Bugungi masala", auto=True, kind="post", mids=[85])
    db.log_reply({"user": "Ali", "comment": "Kurs narxi?", "status": "escalated", "answer": "Ustoz javob beradi"})
    db.log_reply({"user": "Vali", "comment": "x=?", "status": "replied", "answer": "x=4"})
    bot, jobs = Bot(), ThreadPoolExecutor(1)
    panel = webapp.Panel(bot, jobs, db=db)

    code, s = panel.handle("GET", "/api/summary", None)
    assert code == 200 and s["today"]["posts"] == 1 and s["today"]["replies"]["total"] == 2
    assert s["today"]["posts_planned"] == 4
    assert s["posts"][0]["link"] == "https://t.me/kanal/85" and s["channel"] == "https://t.me/kanal"
    assert [r["user"] for r in s["waiting"]] == ["Ali"] and s["replies"][0]["user"] == "Vali"
    assert s["db"] == {"persistent": False, "error": None}

    assert panel.handle("POST", "/api/post", {"kind": "test"})[0] == 200
    assert panel.handle("POST", "/api/post", {"kind": "video"})[0] == 400
    assert panel.handle("POST", "/api/draft", {"topic": "  logarifm  "})[0] == 200
    assert panel.handle("GET", "/api/yoq", None)[0] == 404
    jobs.shutdown(wait=True)
    assert bot.calls == [("auto_post", "test", None), ("draft", "logarifm")]

    code, data = panel.handle("POST", "/api/settings", {"replies": False, "schedule": [{"time": "07:30", "kind": "test"}]})
    assert data["settings"]["replies"] is False and data["settings"]["schedule"] == [{"time": "07:30", "kind": "test"}]
    assert panel.handle("GET", "/api/summary", None)[1]["today"]["posts_planned"] == 1


class DeadDB(store.MemoryStore):
    """Muddati tugagan yoki o'chgan baza."""
    persistent = True

    def _boom(self, *a, **k):
        raise ConnectionError("could not connect to server")

    replies = replies_today = log_reply = _boom


def test_dead_database_does_not_break_panel_or_replies():
    db = DeadDB()
    code, s = webapp.Panel(Bot(), ThreadPoolExecutor(1), db=db).handle("GET", "/api/summary", None)
    assert code == 200 and s["replies"] == [] and "could not connect" in s["db"]["error"]
    tg, ai = FakeTG(), FakeAI()
    c = comments.Commenter(tg, ADMIN, "@kanal", 42, ai=ai, db=db)
    root = {"message_id": 10, "chat": {"id": -1, "type": "supergroup"}, "is_automatic_forward": True,
            "sender_chat": {"username": "kanal"}, "text": "Masala"}
    msg = {"message_id": 20, "chat": {"id": -1, "type": "supergroup"}, "from": {"id": 5}, "text": "savol bor",
           "reply_to_message": root}
    assert c.handle(msg) == "replied"


def test_replies_off_and_limit_come_from_panel_settings():
    db, cfg = store.get(), settings.get()
    tg, ai = FakeTG(), FakeAI()
    c = comments.Commenter(tg, ADMIN, "@kanal", 42, ai=ai, db=db, cfg=cfg)
    root = {"message_id": 10, "chat": {"id": -1, "type": "supergroup"}, "is_automatic_forward": True,
            "sender_chat": {"username": "kanal"}, "text": "Masala"}

    def msg(i):
        return {"message_id": 20 + i, "chat": {"id": -1, "type": "supergroup"}, "from": {"id": 100 + i},
                "text": "savol bor", "reply_to_message": root}

    cfg.update({"replies": False})
    assert c.handle(msg(0)) == "off" and not ai.prompts
    cfg.update({"replies": True, "reply_limit": 1})
    assert c.handle(msg(1)) == "replied" and c.handle(msg(2)) == "limit"
    logged, = db.replies()
    assert logged["status"] == "replied" and logged["comment"] == "savol bor" and logged["answer"] == "<b>Javob</b>"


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
