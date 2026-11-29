"""Webhook server: maxfiy belgini tekshiradi, update'larni to'g'ri joyga yuboradi."""
import json
import threading
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

import pytest

from agent import server


class Recorder:
    def __init__(self, fail=False):
        self.got = []
        self.fail = fail
        self.notes = []
        self.admin = 1

    def handle(self, x):
        self.got.append(x)
        if self.fail:
            raise RuntimeError("buzildi")

    def notify(self, text):
        self.notes.append(text)


def group_update(uid=1):
    return {"update_id": uid, "message": {"chat": {"type": "supergroup"}, "text": "savol"}}


def test_dispatch_routes_comments_and_admin_and_dedupes():
    bot, commenter = Recorder(), Recorder()
    app = server.App(bot, commenter)
    app.dispatch(group_update(1)).result()
    app.dispatch({"update_id": 2, "message": {"chat": {"type": "private"}}}).result()
    assert app.dispatch(group_update(1)) is None  # takroriy update
    assert len(commenter.got) == 1 and len(bot.got) == 1


def test_comment_errors_warn_admin_at_most_once_per_window():
    bot, commenter = Recorder(), Recorder(fail=True)
    app = server.App(bot, commenter)
    app.dispatch(group_update(1)).result()
    app.dispatch(group_update(2)).result()
    assert len(bot.notes) == 1 and "Izohga" in bot.notes[0]


@pytest.fixture
def http():
    bot, commenter = Recorder(), Recorder()
    app = server.App(bot, commenter)
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.make_handler(app, "sir"))
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{httpd.server_port}", app, commenter
    httpd.shutdown()


def post(url, body, secret):
    req = urllib.request.Request(url, data=json.dumps(body).encode(), method="POST",
                                 headers={"X-Telegram-Bot-Api-Secret-Token": secret,
                                          "Content-Type": "application/json"})
    try:
        return urllib.request.urlopen(req, timeout=5).status
    except urllib.error.HTTPError as e:
        return e.code


def test_webhook_checks_secret_and_accepts_updates(http):
    base, app, commenter = http
    assert urllib.request.urlopen(base + "/", timeout=5).status == 200
    assert post(base + server.WEBHOOK_PATH, group_update(5), "noto'g'ri") == 403
    assert post(base + "/boshqa", group_update(6), "sir") == 403
    assert post(base + server.WEBHOOK_PATH, group_update(7), "sir") == 200
    app.comment_jobs.shutdown(wait=True)
    assert [u["text"] for u in commenter.got] == ["savol"]
