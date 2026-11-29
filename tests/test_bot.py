"""Soxta Telegram va soxta Claude bilan bot mantiqini tekshirish."""
import json
from datetime import datetime, time
from types import SimpleNamespace

import pytest

from agent import bot as botmod, config, poll, schedule
from agent.telegram_api import Telegram, TelegramError, strip_html

ADMIN = 111
CHANNEL = "@kanal"
NO_IMAGE = {"kind": "none", "title": "", "lines": [], "functions": [], "x_min": -5, "x_max": 5}
QUIZ = {"topic": "Logarifm", "hashtag": "logarifm", "question": r"$\log_{2} 8 = ?$",
        "options": ["$2$", "$3$", "$4$", "$8$"], "poll_options": ["2", "3", "4", "8"],
        "correct": 1, "explanation": "2³ = 8, demak javob 3."}


class FakeAI:
    """Soxta Claude: structured output so'ralsa, sxemaga mos JSON qaytaradi."""

    def __init__(self):
        self.prompts = []
        self.kwargs = []
        self.messages = self
        self.beta = SimpleNamespace(messages=self)
        self.image = NO_IMAGE
        self.verify = [1]  # tekshiruvchi qaytaradigan javoblar navbati

    def create(self, **kw):
        self.prompts.append(kw["messages"][0]["content"])
        self.kwargs.append(kw)
        props = kw.get("output_config", {}).get("format", {}).get("schema", {}).get("properties", {})
        if "image" in props:
            assert "<brend>" in kw["system"]
            text = json.dumps({"text": f"<b>Post {len(self.prompts)}</b>", "image": self.image})
        elif "poll_options" in props:
            text = json.dumps(QUIZ)
        elif "answer" in props:
            ans = self.verify.pop(0) if len(self.verify) > 1 else self.verify[0]
            text = json.dumps({"working": "...", "answer": ans})
        else:
            text = f"<b>Matn {len(self.prompts)}</b>"
        return SimpleNamespace(stop_reason="end_turn", content=[SimpleNamespace(type="text", text=text)])


class FakeTG:
    def __init__(self, updates=None, fail=None):
        self.calls = []
        self.updates = updates or []
        self.fail = fail or {}
        self.mid = 100

    def call(self, method, **p):
        self.calls.append((method, p))
        if method in self.fail:
            raise TelegramError(self.fail[method])
        if method == "getUpdates":
            return self.updates if "offset" not in p else []
        self.mid += 1
        return {"message_id": self.mid}

    def call_files(self, method, files, **p):
        assert files["photo"][1][:8] == b"\x89PNG\r\n\x1a\n"
        return self.call(method, _file=True, **p)

    send_html = Telegram.send_html
    edit_html = Telegram.edit_html
    send_photo = Telegram.send_photo

    def methods(self):
        return [m for m, _ in self.calls]

    def sent(self, method, **match):
        return [p for m, p in self.calls if m == method and all(p.get(k) == v for k, v in match.items())]


@pytest.fixture(autouse=True)
def tmp_data(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "HISTORY_FILE", tmp_path / "history.jsonl")
    monkeypatch.setattr(config, "QUEUE_FILE", tmp_path / "queue.json")
    monkeypatch.setenv("PUBLISH_TIMES", "09:00,19:00")


def make(updates=None, fail=None):
    tg = FakeTG(updates, fail)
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


# --- qoralamalar ---

def test_daily_draft_goes_to_admin_with_buttons():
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
    ai.verify = [2, 0]  # ikki marta ham tekshiruvchi boshqa javob topadi
    b.send_quiz()
    assert sum("poll_options" in str(k.get("output_config")) for k in ai.kwargs) == 2
    warn = [p for p in tg.sent("sendMessage") if "⚠️" in p["text"]]
    assert warn and "A" in warn[0]["text"] and "B" in warn[0]["text"]


# --- tasdiqlash va kanalga chiqarish ---

def test_publish_now_posts_text_with_formatting_and_logs_history():
    b, tg, _ = make()
    b.handle(press("now"))
    send = tg.sent("sendMessage", chat_id=CHANNEL)[0]
    assert send["text"] == "Salom dunyo" and send["entities"]
    assert "editMessageReplyMarkup" in tg.methods()
    entry = json.loads(config.HISTORY_FILE.read_text(encoding="utf-8").strip())
    assert entry["preview"] == "Salom dunyo"


def test_old_ok_button_still_publishes():
    b, tg, _ = make()
    b.handle(press("ok"))
    assert tg.sent("sendMessage", chat_id=CHANNEL)


def test_publish_quiz_copies_photo_and_quiz_to_channel():
    b, tg, _ = make()
    b.handle(press("now", msg=quiz_msg()))
    photo, = tg.sent("sendPhoto", chat_id=CHANNEL)
    pollp, = tg.sent("sendPoll", chat_id=CHANNEL)
    assert photo["photo"] == "BIG" and photo["caption_entities"]
    assert pollp["type"] == "quiz" and pollp["correct_option_id"] == 1 and pollp["is_anonymous"] is True
    assert tg.methods().index("sendPhoto") < tg.methods().index("sendPoll")


def test_queue_then_publish_when_due():
    b, tg, _ = make()
    b.handle(press("q", msg=quiz_msg()))
    assert not tg.sent("sendPoll", chat_id=CHANNEL)
    (item,) = schedule.load()
    assert item["parts"][0]["type"] == "photo" and item["parts"][1]["type"] == "poll"
    kb = tg.sent("editMessageReplyMarkup")[-1]["reply_markup"]
    assert "chiqadi" in kb["inline_keyboard"][0][0]["text"]

    assert b.publish_due() == 0  # vaqti hali kelmagan
    later = datetime.fromisoformat(item["due"])
    schedule_now = schedule.now
    schedule.now = lambda: later
    try:
        assert b.publish_due() == 1
    finally:
        schedule.now = schedule_now
    assert tg.sent("sendPoll", chat_id=CHANNEL) and schedule.load() == []
    assert tg.sent("editMessageReplyMarkup")[-1]["reply_markup"] == botmod.DONE_KEYBOARD


def test_double_press_publishes_only_once():
    b, tg, _ = make(updates=[press("now", msg=quiz_msg()), press("now", msg=quiz_msg())])
    poll.run(b)
    assert len(tg.sent("sendPoll", chat_id=CHANNEL)) == 1
    assert len(tg.sent("sendPhoto", chat_id=CHANNEL)) == 1
    answers = [p["text"] for p in tg.sent("answerCallbackQuery")]
    assert answers == ["Kanalga joylandi ✅", "Bu post allaqachon kanalga joylangan"]


def test_double_queue_press_queues_once_and_now_takes_it_out():
    b, tg, _ = make()
    b.handle(press("q"))
    b.handle(press("q"))
    assert len(schedule.load()) == 1
    b.handle(press("now"))  # eski klaviaturadagi ⚡: navbatdan olib, darhol chiqaradi
    assert schedule.load() == [] and len(tg.sent("sendMessage", chat_id=CHANNEL)) == 1
    b.handle(press("now"))
    assert len(tg.sent("sendMessage", chat_id=CHANNEL)) == 1


def test_queue_off_publishes_immediately(monkeypatch):
    monkeypatch.setenv("PUBLISH_TIMES", "off")
    b, tg, _ = make()
    b.handle(press("q"))
    assert tg.sent("sendMessage", chat_id=CHANNEL) and schedule.load() == []


def test_queue_list_cancel_and_publish_now():
    b, tg, _ = make()
    b.handle(press("q", msg=draft_msg("Birinchi", mid=5)))
    b.handle(press("q", msg=draft_msg("Ikkinchi", mid=8)))
    a, c = schedule.load()
    assert a["due"] != c["due"]  # bir vaqtga ikkita post qo'yilmaydi

    b.handle(text_msg("/navbat"))
    listing = tg.sent("sendMessage", chat_id=ADMIN)[-1]
    assert "Birinchi" in listing["text"] and len(listing["reply_markup"]["inline_keyboard"]) == 2

    b.handle(press(f"del:{a['id']}", msg={**draft_msg("ro'yxat", mid=50)}))
    assert [i["id"] for i in schedule.load()] == [c["id"]]
    restored = [p for p in tg.sent("editMessageReplyMarkup") if p["message_id"] == a["admin_mid"]][-1]
    assert restored["reply_markup"] == botmod.DRAFT_KEYBOARD

    b.handle(press(f"pub:{c['id']}", msg={**draft_msg("ro'yxat", mid=50)}))
    assert tg.sent("sendMessage", chat_id=CHANNEL, text="Ikkinchi") and schedule.load() == []


def test_next_slot_skips_taken_and_past_times():
    tz = config.TZ
    times = [time(9), time(19)]
    now = datetime(2026, 11, 29, 18, 58, tzinfo=tz)
    first = schedule.next_slot(now, times, set())
    assert first == datetime(2026, 11, 30, 9, tzinfo=tz)  # 19:00 ga 2 daqiqa qolgan: juda yaqin
    second = schedule.next_slot(now, times, {first.isoformat()})
    assert second == datetime(2026, 11, 30, 19, tzinfo=tz)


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
    deleted = {p["message_id"] for p in tg.sent("deleteMessage")}
    assert deleted == {6, 4}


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


def test_commands():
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
    assert len(ai.prompts) == n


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


def test_poll_marks_read_before_handling_and_survives_errors():
    ups = [press("now"), text_msg("mavzu")]
    b, tg, ai = make(updates=ups)
    ai.create = lambda **kw: (_ for _ in ()).throw(RuntimeError("API xato"))
    assert poll.run(b) == 2
    m = tg.methods()
    # birinchi update: avval belgilash, keyin kanalga yuborish
    assert m.index("getUpdates", 1) < m.index("sendMessage")
    # ikkinchi update xato berdi, admin ogohlantirildi
    warn = tg.sent("sendMessage", chat_id=ADMIN)
    assert warn and "API xato" in warn[-1]["text"]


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
