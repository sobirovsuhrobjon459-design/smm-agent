"""Soxta Telegram va soxta Claude bilan bot mantiqini tekshirish."""
import json
from types import SimpleNamespace

import pytest

from agent import bot as botmod, config, poll
from agent.telegram_api import Telegram, TelegramError, strip_html

ADMIN = 111
CHANNEL = "@kanal"


class FakeAI:
    def __init__(self):
        self.prompts = []
        self.messages = self

    def create(self, **kw):
        self.prompts.append(kw["messages"][0]["content"])
        assert "<brend>" in kw["system"]
        return SimpleNamespace(content=[SimpleNamespace(type="text", text=f"<b>Post {len(self.prompts)}</b>")])


class FakeTG:
    def __init__(self, updates=None, fail=None):
        self.calls = []
        self.updates = updates or []
        self.fail = fail or {}

    def call(self, method, **p):
        self.calls.append((method, p))
        if method in self.fail:
            raise TelegramError(self.fail[method])
        if method == "getUpdates":
            return self.updates if "offset" not in p else []
        return {"message_id": 99}

    send_html = Telegram.send_html
    edit_html = Telegram.edit_html

    def methods(self):
        return [m for m, _ in self.calls]


@pytest.fixture(autouse=True)
def tmp_history(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "HISTORY_FILE", tmp_path / "history.jsonl")


def make(updates=None, fail=None):
    tg = FakeTG(updates, fail)
    ai = FakeAI()
    return botmod.Bot(tg, ADMIN, CHANNEL, ai=ai), tg, ai


def draft_msg(text="Salom dunyo"):
    return {"message_id": 5, "chat": {"id": ADMIN, "type": "private"}, "text": text,
            "entities": [{"type": "bold", "offset": 0, "length": 5}], "from": {"id": 1, "is_bot": True}}


def press(action, uid=ADMIN):
    return {"update_id": 1, "callback_query": {"id": "cq", "from": {"id": uid}, "data": action, "message": draft_msg()}}


def text_msg(text, uid=ADMIN, reply=None):
    m = {"message_id": 7, "from": {"id": uid}, "chat": {"id": uid, "type": "private"}, "text": text}
    if reply:
        m["reply_to_message"] = reply
    return {"update_id": 2, "message": m}


def test_daily_draft_goes_to_admin_with_buttons():
    b, tg, ai = make()
    b.send_draft()
    method, p = tg.calls[0]
    assert method == "sendMessage" and p["chat_id"] == ADMIN and p["parse_mode"] == "HTML"
    assert p["reply_markup"] == botmod.DRAFT_KEYBOARD


def test_approve_posts_to_channel_with_formatting_and_logs_history():
    b, tg, _ = make()
    b.handle(press("ok"))
    send = [p for m, p in tg.calls if m == "sendMessage"][0]
    assert send["chat_id"] == CHANNEL and send["text"] == "Salom dunyo" and send["entities"]
    assert "editMessageReplyMarkup" in tg.methods()
    entry = json.loads(config.HISTORY_FILE.read_text(encoding="utf-8").strip())
    assert entry["preview"] == "Salom dunyo"


def test_stranger_cannot_approve_or_command():
    b, tg, _ = make()
    b.handle(press("ok", uid=999))
    b.handle(text_msg("mavzu", uid=999))
    assert tg.calls == []


def test_redo_edits_draft_in_place():
    b, tg, ai = make()
    b.handle(press("redo"))
    assert tg.methods()[0] == "editMessageText"
    assert "boshqacha" in ai.prompts[0]


def test_reject_deletes_or_falls_back():
    b, tg, _ = make(fail={"deleteMessage": "message can't be deleted"})
    b.handle(press("no"))
    assert "editMessageReplyMarkup" in tg.methods()


def test_old_button_answer_error_is_ignored():
    b, tg, _ = make(fail={"answerCallbackQuery": "query is too old"})
    b.handle(press("no"))  # xato ko'tarilmasligi kerak


def test_text_becomes_topic_and_reply_becomes_instruction():
    b, tg, ai = make()
    b.handle(text_msg("vaqtni boshqarish"))
    assert "vaqtni boshqarish" in ai.prompts[0]
    b.handle(text_msg("qisqaroq qil", reply=draft_msg("Eski post")))
    assert "Eski post" in ai.prompts[1] and "qisqaroq qil" in ai.prompts[1]


def test_reja_and_help():
    b, tg, ai = make()
    b.handle(text_msg("/reja"))
    assert "7 kunlik" in ai.prompts[0]
    b.handle(text_msg("/start"))
    assert len(ai.prompts) == 1


def test_bad_html_falls_back_to_plain_text():
    b, tg, _ = make()
    calls = []

    def call(method, **p):
        calls.append(p)
        if p.get("parse_mode"):
            raise TelegramError("Bad Request: can't parse entities")
        return {}

    tg.call = call
    tg.send_html(ADMIN, "<b>Salom &amp; xayr")
    assert calls[-1]["text"] == "Salom & xayr" and "parse_mode" not in calls[-1]


def test_poll_marks_read_before_handling_and_survives_errors():
    ups = [press("ok"), text_msg("mavzu")]
    b, tg, ai = make(updates=ups)
    ai.create = lambda **kw: (_ for _ in ()).throw(RuntimeError("API xato"))
    assert poll.run(b) == 2
    m = tg.methods()
    # birinchi update: avval belgilash, keyin kanalga yuborish
    assert m.index("getUpdates", 1) < m.index("sendMessage")
    # ikkinchi update xato berdi, admin ogohlantirildi
    warn = [p for meth, p in tg.calls if meth == "sendMessage" and p["chat_id"] == ADMIN]
    assert warn and "API xato" in warn[-1]["text"]


def test_strip_html():
    assert strip_html('<a href="x">havola</a> &lt;3') == "havola <3"
