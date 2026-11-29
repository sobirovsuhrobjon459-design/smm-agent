"""Kanal post'i ostidagi izohlarga javob berish."""
import json

import pytest

from agent import comments, history
from conftest import ADMIN, FakeAI, FakeTG

BOT_ID = 42
GROUP = {"id": -100555, "type": "supergroup", "title": "Sukhrobmath chat"}
CHANNEL_CHAT = {"id": -100777, "type": "channel", "username": "kanal", "title": "Kanal"}


def make(**kw):
    tg, ai = FakeTG(), FakeAI()
    return comments.Commenter(tg, ADMIN, "@kanal", BOT_ID, ai=ai, **kw), tg, ai


def post(mid=10, channel_mid=500, text="Bugungi masala: 2x + 3 = 11", **extra):
    return {"message_id": mid, "chat": GROUP, "is_automatic_forward": True, "sender_chat": CHANNEL_CHAT,
            "forward_origin": {"type": "channel", "chat": CHANNEL_CHAT, "message_id": channel_mid},
            "text": text, **extra}


def comment(text="x nechiga teng?", reply=None, uid=7, mid=20, thread=10, **extra):
    return {"message_id": mid, "chat": GROUP, "from": {"id": uid, "first_name": "Ali"}, "text": text,
            "message_thread_id": thread, "reply_to_message": reply if reply is not None else post(), **extra}


def test_answers_question_under_post_with_post_text_as_context():
    c, tg, ai = make()
    assert c.handle(comment()) == "replied"
    sent, = tg.sent("sendMessage", chat_id=GROUP["id"])
    assert sent["text"] == "<b>Javob</b>" and sent["reply_parameters"]["message_id"] == 20
    assert "2x + 3 = 11" in ai.prompts[0] and "x nechiga teng?" in ai.prompts[0] and 'muallif="Ali"' in ai.prompts[0]
    assert ai.kwargs[0]["model"] == "claude-haiku-5-5"


def test_quiz_answer_details_come_from_history():
    history.add("Test", auto=True, kind="test", mids=[500, 501],
                details={"turi": "test", "togri_javob": "B", "yechim": "2³ = 8"})
    c, tg, ai = make()
    c.handle(comment("Javob B", reply=post(channel_mid=501, text=None, poll={"question": "?", "options": []})))
    assert '"togri_javob": "B"' in ai.prompts[0]


def test_history_can_be_read_from_github(monkeypatch):
    monkeypatch.setenv("HISTORY_URL", "https://example.test/history.jsonl")
    monkeypatch.setitem(history._remote, "at", None)
    line = json.dumps({"preview": "masofaviy", "mids": [900], "details": {"togri_javob": "C"}})
    calls = []

    def fake_get(url, timeout):
        calls.append(url)
        return type("R", (), {"status_code": 200, "text": line + "\n"})()

    monkeypatch.setattr(history.requests, "get", fake_get)
    assert history.find(900)["details"]["togri_javob"] == "C"
    assert history.recent() == ["masofaviy"]
    assert len(calls) == 1  # ikkinchi marta keshdan o'qiladi


def test_skips_thanks_emoji_admin_bots_and_people_talking_to_each_other():
    c, tg, ai = make()
    assert c.handle(comment("Rahmat ustoz!")) == "skip"
    assert c.handle(comment("👍🔥")) == "skip"
    assert c.handle(comment("savol", uid=ADMIN)) is None
    assert c.handle(comment("savol", **{"from": {"id": 9, "is_bot": True}})) is None
    other = comment("men ham bilmayman", reply={"message_id": 21, "from": {"id": 8}}, mid=22)
    assert c.handle(other) is None
    assert ai.prompts == [] and tg.calls == []


def test_follow_up_to_bot_reply_keeps_post_context():
    c, tg, ai = make()
    assert c.handle(post()) == "root"  # post guruhga ko'chirilganda eslab qolinadi
    bot_reply = {"message_id": 30, "from": {"id": BOT_ID, "is_bot": True}, "text": "x = 4"}
    assert c.handle(comment("nega 4?", reply=bot_reply, mid=31)) == "replied"
    assert "2x + 3 = 11" in ai.prompts[0] and "x = 4" in ai.prompts[0]


def test_photo_comment_and_photo_post_are_shown_to_claude():
    c, tg, ai = make()
    root = post(text=None, caption="Formula", photo=[{"file_id": "p1", "width": 320, "height": 320},
                                                       {"file_id": "p2", "width": 1280, "height": 1280}])
    msg = comment(text=None, reply=root, photo=[{"file_id": "c1", "width": 800, "height": 600},
                                                 {"file_id": "c2", "width": 2560, "height": 1920}])
    assert c.handle(msg) == "replied"
    assert tg.downloads == ["p2", "c1"]  # juda katta o'lcham tanlanmaydi
    blocks = ai.kwargs[0]["messages"][0]["content"]
    assert [b["type"] for b in blocks] == ["text", "image", "text", "image", "text"]
    assert blocks[1]["source"]["media_type"] == "image/jpeg"


def test_silent_and_escalated_answers():
    c, tg, ai = make()
    ai.reply = {"reply": False, "escalate": False, "text": ""}
    assert c.handle(comment("bugun ob-havo qanday")) == "silent"
    assert not tg.sent("sendMessage")
    ai.reply = {"reply": True, "escalate": True, "text": "Ustoz sizga o'zi javob beradi"}
    assert c.handle(comment("Kurs narxi qancha?", mid=25)) == "replied"
    note, = tg.sent("sendMessage", chat_id=ADMIN)
    assert "Kurs narxi" in note["text"] and "https://t.me/c/555/25?thread=10" in note["text"]


def test_daily_and_per_user_limits(monkeypatch):
    monkeypatch.setenv("REPLY_DAILY_LIMIT", "3")
    c, tg, ai = make()
    assert [c.handle(comment(f"savol {i}", uid=100 + i, mid=40 + i)) for i in range(4)] == \
        ["replied", "replied", "replied", "limit"]
    assert c.handle(comment("yana", uid=200, mid=50)) == "limit"
    assert len(tg.sent("sendMessage", chat_id=ADMIN)) == 1  # ogohlantirish faqat bir marta

    monkeypatch.setenv("REPLY_DAILY_LIMIT", "100")
    c, tg, ai = make(clock=lambda: 1000.0)
    results = [c.handle(comment(f"savol {i}", mid=60 + i)) for i in range(comments.USER_LIMIT + 1)]
    assert results[-1] == "limit" and results.count("replied") == comments.USER_LIMIT


@pytest.mark.parametrize("channel,chat,ok", [
    ("@Kanal", {"username": "kanal"}, True),
    ("-100777", {"id": -100777}, True),
    ("@kanal", {"username": "boshqa"}, False),
])
def test_channel_matching(channel, chat, ok):
    c = comments.Commenter(FakeTG(), ADMIN, channel, BOT_ID)
    assert c._ours(chat) is ok


def test_ignores_private_and_foreign_forwards():
    c, tg, ai = make()
    assert c.handle({**comment(), "chat": {"id": 7, "type": "private"}}) is None
    foreign = post()
    foreign["forward_origin"] = {"type": "channel", "chat": {"username": "begona"}, "message_id": 1}
    foreign["sender_chat"] = {"username": "begona"}
    assert c.handle(comment(reply=foreign)) is None
