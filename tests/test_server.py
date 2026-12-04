"""Server, rejalashtiruvchi, panel API va eski kanalni ko'chirish."""
import hashlib
import hmac
import json
import threading
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from http.server import ThreadingHTTPServer
from urllib.parse import urlencode

import pytest

from agent import config, db as dbmod, migrate, schedule, server, webapp
from agent.scheduler import Scheduler
from conftest import ADMIN, CHANNEL, OWNER, FakeTG, make_tenant

TOKEN = "123:ABC"
TZ = config.TZ


def at(hhmm: str, day: int = 30) -> datetime:
    h, m = map(int, hhmm.split(":"))
    return datetime(2026, 11, day, h, m, tzinfo=TZ)


# --- jadval ---

def test_schedule_clean_and_due_slot():
    s = schedule.clean({"auto_posts": False, "reply_limit": "50", "replies": "ha",
                        "schedule": [{"time": "9:30", "kind": "test"}, {"time": "25:00", "kind": "post"},
                                     {"time": "07:00", "kind": "video"}, {"time": "06:15", "kind": "post"}]})
    assert s == {"auto_posts": False, "reply_limit": 50,
                 "schedule": [{"time": "06:15", "kind": "post"}, {"time": "09:30", "kind": "test"}]}
    sched = [{"time": "08:05", "kind": "post"}, {"time": "13:05", "kind": "test"}]
    assert schedule.due_slot(sched, at("08:04"), set()) is None
    assert schedule.due_slot(sched, at("08:20"), set())["time"] == "08:05"
    assert schedule.due_slot(sched, at("08:20"), {"08:05"}) is None
    assert schedule.due_slot(sched, at("09:40"), set()) is None  # 90 daqiqadan ko'p kechikkan
    assert schedule.next_post_time(sched, at("22:00")) == "ertaga 08:05"


class FakeBot:
    def __init__(self, fail=False):
        self.calls, self.notes, self.admin, self.fail = [], [], ADMIN, fail
        self.username = "smmaiagent"

    def auto_post(self, t, kind, slot=None, post_id=None):
        self.calls.append((t.id, kind, slot))
        if self.fail:
            raise RuntimeError("Claude ishlamadi")

    def send_draft(self, t, topic):
        self.calls.append((t.id, "draft", topic))

    def notify(self, chat_id, text, **kw):
        self.notes.append((chat_id, text))

    def channel_link(self):
        return "https://t.me/smmaiagent?startchannel"

    def leave(self, chat_id):
        self.calls.append(("leave", chat_id))

    def group_link(self):
        return "https://t.me/smmaiagent?startgroup"


def run(s: Scheduler):
    for f in s.tick():
        f.result()


def test_scheduler_posts_each_slot_once_per_tenant(db):
    t = make_tenant(db, settings={"schedule": [{"time": "09:00", "kind": "test"}]})
    t2 = make_tenant(db, owner=333, channel=-3, group=-4, settings={"schedule": [{"time": "09:00", "kind": "post"}]})
    make_tenant(db, owner=444, channel=-5, group=-6, brand=None)  # anketa to'ldirilmagan: post chiqmaydi
    bot, clock = FakeBot(), [at("09:10")]
    s = Scheduler(bot, db, ThreadPoolExecutor(2), clock=lambda: clock[0])
    run(s)
    run(s)  # ikkinchi tekshiruv: takror chiqmaydi
    assert sorted(bot.calls) == sorted([(t.id, "test", "09:00"), (t2.id, "post", "09:00")])
    clock[0] = at("09:10") + timedelta(days=1)  # ertasi kuni yana chiqadi
    run(s)
    assert len(bot.calls) == 4


def test_scheduler_respects_switch_and_subscription(db):
    t = make_tenant(db, settings={"auto_posts": False, "schedule": [{"time": "09:00", "kind": "post"}]})
    bot = FakeBot()
    s = Scheduler(bot, db, ThreadPoolExecutor(1), clock=lambda: at("09:10"))
    run(s)
    db.merge_json(t.id, "settings", {"auto_posts": True})
    db.update_tenant(t.id, trial_until=at("09:10") - timedelta(days=1))  # testdagi soatga nisbatan tugagan
    run(s)
    assert bot.calls == []


def test_scheduler_failure_notifies_and_does_not_retry(db):
    t = make_tenant(db, settings={"schedule": [{"time": "09:00", "kind": "post"}]})
    bot = FakeBot(fail=True)
    s = Scheduler(bot, db, ThreadPoolExecutor(1), clock=lambda: at("09:10"))
    run(s)
    run(s)
    assert len(bot.calls) == 1
    assert {c for c, _ in bot.notes} == {OWNER, ADMIN}


def test_subscription_reminders_are_sent_once(db):
    t = make_tenant(db)
    until = t.active_until
    bot = FakeBot()
    clock = [until - timedelta(days=2)]
    s = Scheduler(bot, db, ThreadPoolExecutor(1), clock=lambda: clock[0])
    s.tick()
    s.tick()
    assert sum("tugaydi" in x for _, x in bot.notes) == 1
    clock[0] = until + timedelta(minutes=5)
    s.tick()
    s.tick()
    assert sum("tugadi" in x for c, x in bot.notes if c == OWNER) == 1


# --- panel ---

def sign(user_id=OWNER, token=TOKEN, auth_date=None, tamper=False):
    fields = {"auth_date": str(auth_date or int(time.time())), "query_id": "AAH",
              "user": json.dumps({"id": user_id, "first_name": "Ali"})}
    check = "\n".join(f"{k}={v}" for k, v in sorted(fields.items()))
    secret = hmac.new(b"WebAppData", token.encode(), hashlib.sha256).digest()
    fields["hash"] = hmac.new(secret, check.encode(), hashlib.sha256).hexdigest()
    if tamper:
        fields["user"] = json.dumps({"id": 999})
    return urlencode(fields)


def test_init_data_signature():
    assert webapp.verify_init_data(sign(), TOKEN)["id"] == OWNER
    assert webapp.verify_init_data(sign(tamper=True), TOKEN) is None
    assert webapp.verify_init_data(sign(token="boshqa"), TOKEN) is None
    assert webapp.verify_init_data(sign(auth_date=int(time.time()) - 2 * 86400), TOKEN) is None
    assert webapp.verify_init_data("%%%", TOKEN) is None


def test_panel_is_scoped_to_owner(db):
    t = make_tenant(db)
    other = make_tenant(db, owner=333, channel=-3, group=-4, username="boshqa")
    db.finish_post(None, t.id, kind="post", preview="Bugungi masala", mids=[85])
    db.log_reply(t.id, {"user": "Vali", "comment": "Kurs narxi?", "status": "escalated"})
    jobs = ThreadPoolExecutor(1)
    bot = FakeBot()
    p = webapp.Panel(bot, db, jobs)

    code, s = p.handle(OWNER, "GET", "/api/summary", None)
    assert code == 200 and s["tenant"]["id"] == t.id and s["tenant"]["status"] == "trial"
    assert s["posts"][0]["link"] == "https://t.me/kanal/85" and s["today"]["posts"] == 1
    assert [r["user"] for r in s["waiting"]] == ["Vali"]
    assert p.handle(333, "GET", "/api/summary", None)[1]["tenant"]["id"] == other.id
    assert p.handle(999, "GET", "/api/summary", None)[1]["onboarding"] is True
    assert p.handle(999, "POST", "/api/post", {"kind": "post"})[0] == 400

    assert p.handle(OWNER, "POST", "/api/post", {"kind": "test"})[0] == 200
    assert p.handle(OWNER, "POST", "/api/post", {"kind": "video"})[0] == 400
    assert p.handle(OWNER, "POST", "/api/draft", {"topic": " logarifm "})[0] == 200
    jobs.shutdown(wait=True)
    assert bot.calls == [(t.id, "test", None), (t.id, "draft", "logarifm")]

    code, data = p.handle(OWNER, "POST", "/api/settings", {"schedule": [{"time": "07:30", "kind": "test"}]})
    assert data["settings"]["schedule"] == [{"time": "07:30", "kind": "test"}]
    assert schedule.effective(db.get_tenant(other.id).settings)["schedule"] != data["settings"]["schedule"]


def test_panel_brand_form_starts_trial(db):
    t, _ = db.link_channel(-7, 555, "", "yangi", "Yangi kanal")
    bot = FakeBot()
    p = webapp.Panel(bot, db, ThreadPoolExecutor(1))
    assert p.handle(555, "GET", "/api/summary", None)[1]["tenant"]["status"] == "setup"
    assert p.handle(555, "POST", "/api/brand", {"subject": "Kimyo"})[0] == 400  # auditoriya yo'q
    code, data = p.handle(555, "POST", "/api/brand", {"subject": "Kimyo", "audience": "abituriyent"})
    assert code == 200 and data["status"] == "trial"
    assert any("Bepul sinov" in x for c, x in bot.notes if c == 555)


@pytest.fixture
def http(db):
    make_tenant(db)
    bot = FakeBot()
    commenter = FakeBot()
    commenter.handle = lambda msg: None
    app = server.App(bot, commenter)
    p = webapp.Panel(bot, db, app.post_jobs)
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.make_handler(app, "sir", panel=p, token=TOKEN))
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{httpd.server_port}", app
    httpd.shutdown()


def call(url, init_data=None, body=None, headers=None):
    h = {"Content-Type": "application/json", **(headers or {})}
    if init_data is not None:
        h["X-Telegram-Init-Data"] = init_data
    req = urllib.request.Request(url, data=json.dumps(body).encode() if body is not None else None, headers=h)
    try:
        with urllib.request.urlopen(req, timeout=5) as r:
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()


def test_http_routes(http):
    base, app = http
    code, page = call(base + "/app")
    assert code == 200 and b"telegram-web-app.js" in page
    assert call(base + "/api/summary", "")[0] == 401
    code, body = call(base + "/api/summary", sign())
    assert code == 200 and json.loads(body)["tenant"]["status"] == "trial"
    upd = {"update_id": 5, "message": {"chat": {"type": "supergroup"}, "text": "savol"}}
    assert call(base + server.WEBHOOK_PATH, body=upd, headers={"X-Telegram-Bot-Api-Secret-Token": "xato"})[0] == 403
    assert call(base + server.WEBHOOK_PATH, body=upd, headers={"X-Telegram-Bot-Api-Secret-Token": "sir"})[0] == 200


def test_dispatch_routes_and_dedupes():
    class Rec(FakeBot):
        def __init__(self, fail=False):
            super().__init__()
            self.got, self.fail_handle = [], fail

        def handle(self, x):
            self.got.append(x)
            if self.fail_handle:
                raise RuntimeError("buzildi")

    bot, com = Rec(fail=True), Rec(fail=True)
    app = server.App(bot, com)
    app.dispatch({"update_id": 1, "message": {"chat": {"type": "supergroup"}}}).result()
    app.dispatch({"update_id": 2, "message": {"chat": {"type": "private"}, "from": {"id": 77}}}).result()
    app.dispatch({"update_id": 3, "message": {"chat": {"type": "supergroup"}}}).result()
    assert app.dispatch({"update_id": 1, "message": {}}) is None
    assert len(com.got) == 2 and len(bot.got) == 1
    assert [c for c, _ in bot.notes] == [ADMIN, 77]  # izoh xatosi bir marta adminga, foydalanuvchiga o'z xatosi


# --- eski kanalni ko'chirish ---

def test_migrate_legacy_channel(db, monkeypatch, tmp_path):
    monkeypatch.setenv("TELEGRAM_CHANNEL_ID", "@sukhrobmath")
    hist = tmp_path / "history.jsonl"
    hist.write_text("\n".join(json.dumps(x) for x in [
        {"date": "2026-11-29", "preview": "Masala", "kind": "post", "auto": True, "mids": [85], "slot": "08:05"},
        {"date": "2026-11-29", "preview": "qoralama"},  # kanalga chiqmagan
        {"date": "2026-11-29", "preview": "Test", "kind": "test", "mids": [86, 87], "details": {"togri_javob": "D"}},
    ]), encoding="utf-8")
    monkeypatch.setattr(config, "HISTORY_FILE", hist)
    pinned = {"message_id": 9, "from": {"is_bot": True},
              "text": migrate.LEGACY_MARKER + " (o'chirmang)\n" + json.dumps({"schedule": [{"time": "10:00", "kind": "test"}]})}
    tg = FakeTG(chats={"@sukhrobmath": {"id": -100777, "username": "sukhrobmath", "title": "Sukhrobmath",
                                         "linked_chat_id": -100888},
                       ADMIN: {"id": ADMIN, "pinned_message": pinned}})
    tid = migrate.bootstrap(tg, db, ADMIN)
    t = db.get_tenant(tid)
    assert t.owner_id == ADMIN and t.group_id == -100888 and t.status == "active" and "Sukhrobmath" in t.brand["raw"]
    assert schedule.effective(t.settings)["schedule"] == [{"time": "10:00", "kind": "test"}]
    assert db.post_by_mid(t.id, 87).details["togri_javob"] == "D" and len(db.posts(t.id)) == 2
    assert db.slots_taken(t.id, "2026-11-29") == {"08:05"}
    assert migrate.bootstrap(tg, db, ADMIN) is None  # ikkinchi marta hech narsa qilmaydi


def test_keep_awake_pings_own_url_until_stopped():
    import threading
    from agent.server import keep_awake

    stop = threading.Event()
    calls = []

    def fake_get(url, timeout):
        calls.append(url)
        if len(calls) == 1:
            raise OSError("tarmoq xatosi")  # bitta xato siklni to'xtatmasin
        if len(calls) >= 3:
            stop.set()

    keep_awake("https://smm.example/", interval=0, stop=stop, get=fake_get)
    assert calls == ["https://smm.example/"] * 3


def test_keep_awake_without_url_does_nothing():
    from agent.server import keep_awake

    keep_awake("", interval=0, get=lambda *a, **k: (_ for _ in ()).throw(AssertionError("chaqirilmasligi kerak")))


def test_day_timeline_statuses():
    sched = [{"time": "13:00", "kind": "post"}, {"time": "07:00", "kind": "post"},
             {"time": "10:00", "kind": "test"}, {"time": "18:00", "kind": "test"}, {"time": "08:00", "kind": "post"}]
    posts = {"07:00": {"status": "done", "preview": "Logarifm", "link": "https://t.me/k/1"},
             "10:00": {"status": "failed", "preview": "", "link": ""}}
    rows = schedule.day_timeline(sched, posts, at("12:30"))
    assert [(r["time"], r["status"], r["next"]) for r in rows] == [
        ("07:00", "done", False), ("08:00", "missed", False), ("10:00", "failed", False),
        ("13:00", "planned", True), ("18:00", "planned", False)]
    assert rows[0]["preview"] == "Logarifm" and rows[3]["minutes"] == 30
    due = schedule.day_timeline(sched, posts, at("13:10"))
    assert [(r["time"], r["status"], r["next"]) for r in due][3] == ("13:00", "due", True)


def test_panel_switches_between_owner_channels(db):
    first = make_tenant(db)
    second = make_tenant(db, channel=-7, group=-8, username="ikkinchi")
    stranger = make_tenant(db, owner=333, channel=-3, group=-4, username="begona")
    p = webapp.Panel(FakeBot(), db, ThreadPoolExecutor(1))

    s = p.handle(OWNER, "GET", "/api/summary", None)[1]
    assert s["tenant"]["id"] == second.id  # tanlanmagan bo'lsa: oxirgi ulangani
    assert [c["id"] for c in s["channels"]] == [second.id, first.id]
    assert p.handle(OWNER, "GET", "/api/summary", None, str(first.id))[1]["tenant"]["id"] == first.id
    # begona kanal yoki noto'g'ri qiymat: o'ziniki (oxirgisi) qaytadi, begonasi hech qachon emas
    assert p.handle(OWNER, "GET", "/api/summary", None, str(stranger.id))[1]["tenant"]["id"] == second.id
    assert p.handle(OWNER, "GET", "/api/summary", None, "abc")[1]["tenant"]["id"] == second.id
    # o'zgarishlar tanlangan kanalga yoziladi
    assert p.handle(OWNER, "POST", "/api/settings", {"auto_posts": False}, str(first.id))[0] == 200
    assert db.get_tenant(first.id).settings.get("auto_posts") is False
    assert db.get_tenant(second.id).settings.get("auto_posts") is not False


def test_owner_can_disconnect_a_channel(db):
    keep = make_tenant(db)
    gone = make_tenant(db, channel=-7, group=-8, username="ikkinchi")
    bot = FakeBot()
    p = webapp.Panel(bot, db, ThreadPoolExecutor(1))
    assert p.handle(OWNER, "POST", "/api/channel/remove", {}, str(gone.id))[0] == 400  # tasdiqsiz uzilmaydi
    assert p.handle(OWNER, "POST", "/api/channel/remove", {"confirm": True}, str(gone.id))[0] == 200
    assert db.get_tenant(gone.id).removed and not db.get_tenant(keep.id).removed
    assert ("leave", -7) in bot.calls and ("leave", -8) in bot.calls
    assert [c["id"] for c in p.handle(OWNER, "GET", "/api/summary", None)[1]["channels"]] == [keep.id]
    # bot qayta admin qilinsa, o'sha yozuv (obuna muddati bilan) qaytadi
    until = db.get_tenant(gone.id).active_until
    back, created = db.link_channel(-7, OWNER, title="Qaytgan")
    assert back.id == gone.id and not created and not back.removed and back.active_until == until
