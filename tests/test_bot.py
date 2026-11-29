"""Soxta Telegram va soxta Claude bilan bot mantiqini tekshirish."""
from types import SimpleNamespace

import pytest

from agent import autopost, bot as botmod, config, history
from agent.telegram_api import TelegramError, strip_html
from conftest import ADMIN, CHANNEL, NO_IMAGE, FakeAI, FakeTG, history_lines


def make(fail=None):
    tg = FakeTG(fail)
    ai = FakeAI()
    return botmod.Bot(tg, ADMIN, CHANNEL, ai=ai), tg, ai


BOT_FROM = {"id": 1, "is_bot": True}


def draft_msg(text="Salom dunyo", mid=5):
    return {"message_id": mid, "chat": {"id": ADMIN, "type": "private"}, "text": text,
            "entities": [{"type": "bold", "offset": 0, "length": 5}], "from": BOT_FROM}


def photo_msg(mid=4, caption="🧮 Test · Logarifm\n\nyeching"):
    return {"message_id": mid, "chat": {"id": ADMIN, "type": "private"}, "from": BOT_FROM,
            "photo": [{"file_id": "small"}, {"file_id": "BIG"}], "caption": caption,
            "caption_entities": [{"type": "bold", "offset": 2, "length": 4}]}


def quiz_msg(mid=6):
    return {"message_id": mid, "chat": {"id": ADMIN, "type": "private"}, "from": BOT_FROM,
            "reply_to_message": photo_msg(),
            "poll": {"question": botmod.POLL_QUESTION, "type": "quiz", "correct_option_id": 1,
                     "explanation": "2³ = 8", "options": [{"text": o, "voter_count": 0} for o in "2348"]}}


def press(action, uid=ADMIN, msg=None):
    return {"update_id": 1, "callback_query": {"id": "cq", "from": {"id": uid}, "data": action,
                                               "message": msg or draft_msg()}}


def text_msg(text, uid=ADMIN, reply=None):
    m = {"message_id": 7, "from": {"id": uid}, "chat": {"id": uid, "type": "private"}, "text": text}
    if reply:
        m["reply_to_message"] = reply
    return {"update_id": 2, "message": m}


# --- avtomatik postlar ---

def test_auto_post_goes_straight_to_channel_and_is_recorded():
    b, tg, ai = make()
    assert b.auto_post("post") == "post"
    send, = tg.sent("sendMessage")
    assert send["chat_id"] == CHANNEL and send.get("reply_markup") is None
    entry, = history_lines()
    assert entry["auto"] and entry["kind"] == "post" and entry["mids"] == [101]
    assert entry["details"]["text"] == "Post 1" and entry["date"] == history.today()


def test_auto_quiz_posts_image_and_quiz_with_answer_details():
    b, tg, ai = make()
    assert b.auto_post("test") == "test"
    photo, = tg.sent("sendPhoto", chat_id=CHANNEL)
    pollp, = tg.sent("sendPoll", chat_id=CHANNEL)
    assert pollp["type"] == "quiz" and pollp["correct_option_id"] == 1 and pollp["reply_markup"] is None
    assert pollp["reply_parameters"]["message_id"] == 101
    entry, = history_lines()
    assert entry["mids"] == [101, 102] and entry["details"]["togri_javob"] == "B"
    assert entry["details"]["variantlar"]["B"] == "3" and "log" in entry["details"]["savol"]


def test_auto_quiz_that_fails_verification_is_not_published():
    b, tg, ai = make()
    ai.verify = [2, 0]  # tekshiruvchi ikki marta ham boshqa javob topadi
    assert b.auto_post("test") == "post"
    assert not tg.sent("sendPoll")
    warn = tg.sent("sendMessage", chat_id=ADMIN)
    assert warn and "chiqarilmadi" in warn[0]["text"]
    assert tg.sent("sendMessage", chat_id=CHANNEL)


def test_autopost_follows_daily_plan(monkeypatch):
    assert [autopost.choose(["post", "test"], n) for n in range(4)] == ["post", "test", "post", "test"]
    monkeypatch.setenv("AUTO_PLAN", "test, post, nimadir")
    assert config.auto_plan() == ["test", "post"]
    monkeypatch.setenv("AUTO_PLAN", "")
    assert config.auto_plan() == ["post", "test", "post", "test"]
    history.add("eski", auto=True, kind="post")
    history.add("qo'lda")
    assert history.auto_count_today() == 1


# --- qoralamalar ---

def test_draft_goes_to_admin_with_buttons():
    b, tg, ai = make()
    b.send_draft()
    method, p = tg.calls[0]
    assert method == "sendMessage" and p["chat_id"] == ADMIN and p["parse_mode"] == "HTML"
    assert p["reply_markup"] == botmod.DRAFT_KEYBOARD
    # Standart model: Haiku (server tomonidagi zaxira model unda yo'q, shuning uchun fallbacks yuborilmaydi)
    assert ai.kwargs[0]["model"] == "claude-haiku-5-5" and "fallbacks" not in ai.kwargs[0]


def test_sonnet_model_uses_server_fallback(monkeypatch):
    monkeypatch.setenv("CLAUDE_MODEL", "claude-sonnet-5-5")
    b, tg, ai = make()
    b.send_draft()
    assert ai.kwargs[0]["model"] == "claude-sonnet-5-5" and ai.kwargs[0]["fallbacks"] == "default"


def test_formula_post_is_sent_as_photo_with_caption():
    b, tg, ai = make()
    ai.image = {**NO_IMAGE, "kind": "formula", "title": "Logarifm", "lines": [r"$\log_{a} 1 = 0$"]}
    b.send_draft()
    (p,) = tg.sent("sendPhoto")
    assert p["_file"] and p["caption"].startswith("<b>Post") and p["reply_markup"] == botmod.DRAFT_KEYBOARD


def test_broken_graph_falls_back_to_text_post():
    b, tg, ai = make()
    ai.image = {**NO_IMAGE, "kind": "graph", "functions": [{"expr": "__import__('os')", "label": "x"}]}
    b.send_draft()
    assert tg.methods() == ["sendMessage"]


def test_quiz_sends_image_then_quiz_poll_replying_to_it():
    b, tg, ai = make()
    b.send_quiz("logarifm")
    photo, = tg.sent("sendPhoto")
    pollp, = tg.sent("sendPoll")
    assert "Logarifm" in photo["caption"] and "#logarifm" in photo["caption"]
    assert pollp["type"] == "quiz" and pollp["correct_option_id"] == 1
    assert [o["text"] for o in pollp["options"]] == ["2", "3", "4", "8"]
    assert pollp["reply_parameters"]["message_id"] == 101  # rasm xabari
    assert pollp["reply_markup"] == botmod.DRAFT_KEYBOARD
    assert not [p for p in tg.sent("sendMessage") if "⚠️" in p["text"]]


def test_quiz_mismatch_retries_then_warns():
    b, tg, ai = make()
    ai.verify = [2, 0]
    b.send_quiz()
    assert sum("poll_options" in str(k.get("output_config")) for k in ai.kwargs) == 2
    warn = [p for p in tg.sent("sendMessage") if "⚠️" in p["text"]]
    assert warn and "A" in warn[0]["text"] and "B" in warn[0]["text"]


# --- qoralamani kanalga chiqarish ---

def test_publish_now_posts_text_with_formatting_and_logs_history():
    b, tg, _ = make()
    b.handle(press("now"))
    send = tg.sent("sendMessage", chat_id=CHANNEL)[0]
    assert send["text"] == "Salom dunyo" and send["entities"]
    assert tg.sent("editMessageReplyMarkup")[-1]["reply_markup"] == botmod.DONE_KEYBOARD
    entry, = history_lines()
    assert entry["preview"] == "Salom dunyo" and entry["mids"] == [101]


@pytest.mark.parametrize("old", ["ok", "q"])
def test_old_buttons_still_publish(old):
    b, tg, _ = make()
    b.handle(press(old))
    assert tg.sent("sendMessage", chat_id=CHANNEL)


def test_publish_quiz_copies_photo_and_quiz_to_channel():
    b, tg, _ = make()
    b.handle(press("now", msg=quiz_msg()))
    photo, = tg.sent("sendPhoto", chat_id=CHANNEL)
    pollp, = tg.sent("sendPoll", chat_id=CHANNEL)
    assert photo["photo"] == "BIG" and photo["caption_entities"]
    assert pollp["type"] == "quiz" and pollp["correct_option_id"] == 1 and pollp["is_anonymous"] is True
    assert pollp["reply_parameters"]["message_id"] == 101
    assert tg.methods().index("sendPhoto") < tg.methods().index("sendPoll")


def test_double_press_publishes_only_once():
    b, tg, _ = make()
    b.handle(press("now", msg=quiz_msg()))
    b.handle(press("now", msg=quiz_msg()))
    assert len(tg.sent("sendPoll", chat_id=CHANNEL)) == 1
    answers = [p["text"] for p in tg.sent("answerCallbackQuery")]
    assert answers == ["Kanalga joylandi ✅", "Bu post allaqachon kanalga joylangan"]


def test_old_queue_buttons_explain_queue_is_gone():
    b, tg, _ = make()
    b.handle(press("pub:abc"))
    assert not tg.sent("sendMessage", chat_id=CHANNEL)
    assert "avtomatik" in tg.sent("answerCallbackQuery")[0]["text"]


# --- boshqa tugmalar va buyruqlar ---

def test_stranger_cannot_approve_or_command():
    b, tg, _ = make()
    b.handle(press("now", uid=999))
    b.handle(text_msg("mavzu", uid=999))
    assert tg.calls == []


def test_redo_edits_text_draft_in_place():
    b, tg, ai = make()
    b.handle(press("redo"))
    assert tg.methods()[0] == "editMessageText"
    assert "boshqacha" in ai.prompts[0]


def test_redo_quiz_makes_new_quiz_on_same_topic_and_deletes_old():
    b, tg, ai = make()
    b.handle(press("redo", msg=quiz_msg()))
    assert "Logarifm" in ai.prompts[0]
    assert tg.sent("sendPoll", chat_id=ADMIN)
    assert {p["message_id"] for p in tg.sent("deleteMessage")} == {6, 4}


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


def test_commands(monkeypatch):
    b, tg, ai = make()
    b.handle(text_msg("/reja"))
    assert "7 kunlik" in ai.prompts[-1]
    b.handle(text_msg("/youtube kvadrat tenglama"))
    assert "Shorts" in ai.prompts[-1] and "kvadrat tenglama" in ai.prompts[-1]
    b.handle(text_msg("/reklama kursga yozilish"))
    assert "kursga yozilish" in ai.prompts[-1]
    b.handle(text_msg("/test trigonometriya"))
    assert "trigonometriya" in ai.prompts[-2] and tg.sent("sendPoll")
    n = len(ai.prompts)
    b.handle(text_msg("/start"))
    b.handle(text_msg("/navbat"))
    assert len(ai.prompts) == n
    ran = []
    monkeypatch.setattr(botmod.check, "run", lambda: ran.append(1))
    b.handle(text_msg("/holat"))
    assert ran == [1]


def test_instagram_sends_image_and_plain_caption():
    b, tg, ai = make()
    ai.image = {**NO_IMAGE, "kind": "formula", "title": "Formula", "lines": ["$a^{2}-b^{2}=(a-b)(a+b)$"]}
    b.handle(text_msg("/insta qisqa ko'paytirish"))
    assert tg.sent("sendPhoto")
    caption = tg.sent("sendMessage")[-1]
    assert caption["text"] == "Post 1" and caption["reply_parameters"]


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


def test_refusal_raises_clear_error():
    b, tg, ai = make()
    ai.create = lambda **kw: SimpleNamespace(stop_reason="refusal", content=[])
    with pytest.raises(RuntimeError, match="rad etdi"):
        b.send_draft()


def test_missing_api_key_gives_clear_message(monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    b, tg, _ = make()
    b.ai = None  # haqiqiy mijoz yaratilishi kerak
    with pytest.raises(RuntimeError, match="ANTHROPIC_API_KEY qo'shilmagan"):
        b.send_draft()


def test_strip_html():
    assert strip_html('<a href="x">havola</a> &lt;3') == "havola <3"


def test_card_brand_reads_brand_file():
    name, handle = config.card_brand()
    assert name == "Sukhrobmath" and handle == "@sukhrobmath"
