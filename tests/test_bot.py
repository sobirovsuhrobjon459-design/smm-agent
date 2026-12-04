"""Bot (ko'p mijozli): kanal ulash, avtomatik postlar, qoralamalar, obuna holati, platforma egasi buyruqlari."""
from datetime import timedelta
from types import SimpleNamespace

import pytest

from agent import bot as botmod, brand as brandmod, db as dbmod
from agent.telegram_api import TelegramError, strip_html
from conftest import ADMIN, BOT_ID, CHANNEL, GROUP, NO_IMAGE, OWNER, FakeAI, FakeTG, make_tenant

BOT_FROM = {"id": BOT_ID, "is_bot": True}


def draft_msg(text="Salom dunyo", mid=5, chat=OWNER):
    return {"message_id": mid, "chat": {"id": chat, "type": "private"}, "text": text,
            "entities": [{"type": "bold", "offset": 0, "length": 5}], "from": BOT_FROM}


def photo_msg(mid=4, caption="🧮 Test · Logarifm\n\nyeching"):
    return {"message_id": mid, "chat": {"id": OWNER, "type": "private"}, "from": BOT_FROM,
            "photo": [{"file_id": "small"}, {"file_id": "BIG"}], "caption": caption}


def quiz_msg(mid=6):
    return {"message_id": mid, "chat": {"id": OWNER, "type": "private"}, "from": BOT_FROM,
            "reply_to_message": photo_msg(),
            "poll": {"question": botmod.POLL_QUESTION, "type": "quiz", "correct_option_id": 1,
                     "explanation": "2³ = 8", "options": [{"text": o} for o in "2348"]}}


def press(action, uid=OWNER, msg=None):
    return {"update_id": 1, "callback_query": {"id": "cq", "from": {"id": uid}, "data": action,
                                               "message": msg or draft_msg()}}


def text_msg(text, uid=OWNER, reply=None):
    m = {"message_id": 7, "from": {"id": uid, "first_name": "Ali"}, "chat": {"id": uid, "type": "private"},
         "text": text}
    if reply:
        m["reply_to_message"] = reply
    return {"update_id": 2, "message": m}


def membership(chat, status, who=OWNER, can_post=True):
    return {"update_id": 3, "my_chat_member": {
        "chat": chat, "from": {"id": who, "first_name": "Vali", "last_name": "Karimov"},
        "new_chat_member": {"status": status, "user": {"id": BOT_ID}, "can_post_messages": can_post}}}


# --- avtomatik postlar ---

def test_auto_post_uses_tenant_brand_and_records_cost(world):
    assert world.bot.auto_post(world.t, "post", slot="09:00") == "post"
    send, = world.tg.sent("sendMessage")
    assert send["chat_id"] == CHANNEL and send.get("reply_markup") is None
    assert "Ali ustoz" in world.ai.systems[0] and "abituriyentlar" in world.ai.systems[0]
    p, = world.db.posts(world.t.id)
    assert p.auto and p.mids == [101] and p.details["text"] == "Post 1"
    assert world.db.cost_since("2000-01-01", world.t.id) == pytest.approx((1000 * 0.10 + 500 * 0.50) / 1e6)


def test_auto_quiz_is_one_message_poll_with_image(world):
    assert world.bot.auto_post(world.t, "test") == "test"
    pollp, = world.tg.sent("sendPoll", chat_id=CHANNEL)
    assert pollp["_file"] and pollp["media"] == {"type": "photo", "media": "attach://card"}
    assert pollp["type"] == "quiz" and pollp["correct_option_id"] == 1 and "Logarifm" in pollp["question"]
    assert not world.tg.sent("sendPhoto") and not pollp.get("reply_parameters")
    p, = world.db.posts(world.t.id)
    assert p.kind == "test" and p.details["togri_javob"] == "B" and p.mids == [101]


def test_auto_quiz_falls_back_to_image_then_poll(world):
    world.tg.fail_poll_media = True  # Telegram rasmli so'rovnomani qabul qilmasa
    assert world.bot.auto_post(world.t, "test") == "test"
    photo, = world.tg.sent("sendPhoto", chat_id=CHANNEL)
    pollp, = world.tg.sent("sendPoll", chat_id=CHANNEL)
    assert pollp["reply_parameters"] == {"message_id": 101} and "media" not in pollp
    assert world.db.posts(world.t.id)[0].mids == [101, 102]


def test_auto_quiz_failing_verification_is_replaced_by_post(world):
    world.ai.verify = [2, 0]
    assert world.bot.auto_post(world.t, "test") == "post"
    assert not world.tg.sent("sendPoll")
    assert any("chiqarilmadi" in x for x in world.tg.texts_to(OWNER))


def test_formula_image_carries_tenant_brand(world, monkeypatch):
    seen = {}
    monkeypatch.setattr(botmod.images, "formula_card",
                        lambda title, lines, name, handle, theme_name=None: seen.update(name=name, handle=handle) or b"\x89PNG\r\n\x1a\n")
    world.ai.image = {**NO_IMAGE, "kind": "formula", "title": "F", "lines": ["$a$"]}
    world.bot.send_draft(world.t)
    assert seen == {"name": "Ali ustoz", "handle": "@kanal"}


# --- kanal ulash ---

def test_adding_bot_to_channel_creates_tenant_and_guides_owner(db):
    tg = FakeTG(chats={-5005: {"id": -5005, "linked_chat_id": -6006}})
    b = botmod.Bot(tg, db, ADMIN, username="smmaiagent", public_url="https://srv.example", ai=FakeAI())
    b.handle(membership({"id": -5005, "type": "channel", "title": "Fizika", "username": "fizika"}, "administrator",
                        who=333))
    t = db.tenant_by_channel(-5005)
    assert t.owner_id == 333 and t.owner_name == "Vali Karimov" and t.status == "setup" and t.trial_until is None
    guide = tg.sent("sendMessage", chat_id=333)[0]
    assert "Fizika" in guide["text"] and "Brend anketasi" in str(guide["reply_markup"])
    assert "startgroup" in str(guide["reply_markup"])  # izohlar guruhi bor: unga qo'shish tugmasi
    assert any("Yangi mijoz" in x for x in tg.texts_to(ADMIN))

    # Bot izohlar guruhiga qo'shiladi
    tg.chats[-6006] = {"id": -6006, "linked_chat_id": -5005}
    b.handle(membership({"id": -6006, "type": "supergroup", "title": "Fizika chat"}, "administrator", who=333))
    assert db.tenant_by_channel(-5005).group_id == -6006
    assert any("Izohlar guruhi ulandi" in x for x in tg.texts_to(333))


def test_channel_without_post_rights_is_not_linked(db):
    tg = FakeTG()
    b = botmod.Bot(tg, db, ADMIN, ai=FakeAI())
    b.handle(membership({"id": -5005, "type": "channel", "title": "K"}, "administrator", can_post=False))
    assert db.tenant_by_channel(-5005) is None and "Post joylash" in tg.texts_to(OWNER)[0]


def test_removing_bot_from_channel_stops_tenant(world):
    world.bot.handle(membership({"id": CHANNEL, "type": "channel", "title": "K"}, "left"))
    t = world.db.get_tenant(world.t.id)
    assert t.removed and not t.is_active() and t.status == "removed"
    assert any("chiqarildi" in x for x in world.tg.texts_to(OWNER))


def test_brand_saved_starts_trial(db):
    t, _ = db.link_channel(-1, 5, "", "k", "K")
    assert t.status == "setup" and not t.is_active()
    t = db.save_brand(t.id, brandmod.clean(BRAND_FORM))
    assert t.status == "trial" and t.is_active()
    assert timedelta(days=2) < t.active_until - dbmod.now() <= timedelta(days=3)
    first_until = t.active_until
    assert db.save_brand(t.id, {"subject": "Fizika", "audience": "maktab"}).active_until == first_until


BRAND_FORM = {"name": "Vali", "subject": "Fizika", "audience": "9-11 sinf", "topics": "mexanika",
              "samples": ["Birinchi namuna", "", "Ikkinchi"], "boshqa": "x"}


def test_brand_text_from_form_and_raw():
    data = brandmod.clean(BRAND_FORM)
    assert data["samples"] == ["Birinchi namuna", "Ikkinchi"] and "boshqa" not in data
    text = brandmod.text(data, "Fizika kanali", "fizika")
    assert "Fan: Fizika" in text and "@fizika" in text and "unicode" in text and "Birinchi namuna" in text
    lit = brandmod.text({"subject": "Ingliz tili", "audience": "IELTS"}, "English")
    assert "unicode belgilardan" not in lit  # formulalar bo'limi faqat aniq fanlar uchun
    assert brandmod.text({"raw": "# Eski brend"}) == "# Eski brend"
    assert brandmod.card_title({"raw": "- Brend: Sukhrobmath\n"}) == "Sukhrobmath"


# --- qoralamalar va tugmalar ---

def test_draft_goes_to_owner_and_publishes_to_their_channel(world):
    world.bot.handle(text_msg("logarifm"))
    first = world.tg.calls[0][1]
    assert first["chat_id"] == OWNER and first["reply_markup"] == botmod.DRAFT_KEYBOARD
    assert "logarifm" in world.ai.prompts[0]
    world.bot.handle(press("now"))
    world.bot.handle(press("now"))
    assert len(world.tg.sent("sendMessage", chat_id=CHANNEL)) == 1
    assert [p["text"] for p in world.tg.sent("answerCallbackQuery")] == \
        ["Kanalga joylandi ✅", "Bu post allaqachon kanalga joylangan"]


def test_publish_quiz_draft(world):
    world.bot.handle(press("now", msg=quiz_msg()))
    photo, = world.tg.sent("sendPhoto", chat_id=CHANNEL)
    pollp, = world.tg.sent("sendPoll", chat_id=CHANNEL)
    assert photo["photo"] == "BIG" and pollp["correct_option_id"] == 1
    assert world.db.posts(world.t.id)[0].kind == "test"


def test_publish_quiz_draft_with_image_inside_poll(world):
    msg = quiz_msg()
    del msg["reply_to_message"]
    msg["poll"]["media"] = {"photo": [{"file_id": "SMALL"}, {"file_id": "CARD"}]}
    world.bot.handle(press("now", msg=msg))
    pollp, = world.tg.sent("sendPoll", chat_id=CHANNEL)
    assert pollp["media"] == {"type": "photo", "media": "CARD"} and not world.tg.sent("sendPhoto", chat_id=CHANNEL)


def test_redo_and_reject(world):
    world.bot.handle(press("redo"))
    assert world.tg.methods()[0] == "editMessageText" and "boshqacha" in world.ai.prompts[0]
    world.bot.handle(press("redo", msg=quiz_msg()))
    assert {p["message_id"] for p in world.tg.sent("deleteMessage")} == {6, 4}


def test_reply_to_draft_rewrites_with_instruction(world):
    world.bot.handle(text_msg("qisqaroq qil", reply=draft_msg("Eski post")))
    assert "Eski post" in world.ai.prompts[0] and "qisqaroq qil" in world.ai.prompts[0]


def test_commands(world):
    world.bot.handle(text_msg("/reja"))
    assert "7 kunlik" in world.ai.prompts[-1]
    world.bot.handle(text_msg("/test trigonometriya"))
    assert world.tg.sent("sendPoll", chat_id=OWNER)
    world.bot.handle(text_msg("/youtube kvadrat"))
    assert "Shorts" in world.ai.prompts[-1]
    n = len(world.ai.prompts)
    world.bot.handle(text_msg("/holat"))
    assert "Bepul sinov" in world.tg.texts_to(OWNER)[-1] and "Izohlar guruhi ulangan" in world.tg.texts_to(OWNER)[-1]
    world.bot.handle(text_msg("/panel"))
    assert "web_app" in str(world.tg.sent("sendMessage", chat_id=OWNER)[-1]["reply_markup"])
    assert len(world.ai.prompts) == n


def test_newcomer_gets_welcome_with_add_to_channel_button(world):
    world.bot.handle(text_msg("salom", uid=999))
    msg = world.tg.sent("sendMessage", chat_id=999)[0]
    assert "bepul" in msg["text"] and "startchannel" in str(msg["reply_markup"])
    assert not world.ai.prompts


def test_setup_and_expired_owners_are_told_what_to_do(world, db):
    t2, _ = db.link_channel(-7, 444, "", "k2", "K2")
    world.bot.handle(text_msg("mavzu", uid=444))
    assert "anketasini" in world.tg.texts_to(444)[-1]
    db.update_tenant(world.t.id, trial_until=dbmod.now() - timedelta(days=1))
    world.bot.handle(text_msg("mavzu"))
    assert "tugagan" in world.tg.texts_to(OWNER)[-1] and not world.ai.prompts
    world.bot.handle(press("now"))
    assert not world.tg.sent("sendMessage", chat_id=CHANNEL)


def test_owner_of_other_tenant_cannot_press_buttons_for_this_one(world, db):
    world.bot.handle(press("now", uid=999))  # kanali yo'q odam
    assert not world.tg.sent("sendMessage", chat_id=CHANNEL)


# --- platforma egasi ---

def test_admin_lists_and_extends_tenants(world):
    world.bot.auto_post(world.t, "post")
    world.bot.handle(text_msg("/mijozlar", uid=ADMIN))
    listing = world.tg.texts_to(ADMIN)[-1]
    assert f"#{world.t.id}" in listing and "Ali ustoz kanali" in listing and "$0.00" in listing
    world.bot.handle(text_msg(f"/uzaytir {world.t.id} 30", uid=ADMIN))
    t = world.db.get_tenant(world.t.id)
    assert t.status == "active" and t.active_until - dbmod.now() > timedelta(days=32)
    assert any("uzaytirildi" in x for x in world.tg.texts_to(OWNER))
    world.bot.handle(text_msg("/uzaytir xato", uid=ADMIN))
    assert "Format" in world.tg.texts_to(ADMIN)[-1]


def test_admin_commands_are_ignored_for_others(world):
    world.bot.handle(text_msg(f"/uzaytir {world.t.id} 365"))
    assert world.db.get_tenant(world.t.id).paid_until is None


# --- umumiy ---

def test_default_model_is_haiku_and_sonnet_uses_fallback(world, monkeypatch):
    world.bot.send_draft(world.t)
    assert world.ai.kwargs[0]["model"] == "claude-haiku-5-5" and "fallbacks" not in world.ai.kwargs[0]
    monkeypatch.setenv("CLAUDE_MODEL", "claude-sonnet-5-5")
    world.bot.send_draft(world.t)
    assert world.ai.kwargs[1]["fallbacks"] == "default"


def test_refusal_and_missing_key(world, monkeypatch):
    world.ai.create = lambda **kw: SimpleNamespace(stop_reason="refusal", content=[])
    with pytest.raises(RuntimeError, match="rad etdi"):
        world.bot.send_draft(world.t)
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    world.bot.ai = None
    with pytest.raises(RuntimeError, match="ANTHROPIC_API_KEY"):
        world.bot.send_draft(world.t)


def test_bad_html_falls_back_to_plain_text():
    tg = FakeTG()
    calls = []

    def call(method, **p):
        calls.append(p)
        if p.get("parse_mode"):
            raise TelegramError("Bad Request: can't parse entities")
        return {}

    tg.call = call
    tg.send_html(1, "<b>Salom &amp; xayr")
    assert calls[-1]["text"] == "Salom & xayr" and "parse_mode" not in calls[-1]
    assert strip_html('<a href="x">havola</a> &lt;3') == "havola <3"


def test_non_stem_channel_gets_no_math_rules():
    """Ona tili kanaliga matematik qoidalar (grafik, LaTeX, "masala") berilmaydi va fan qat'iy belgilanadi."""
    from agent import writer

    ona = {"name": "Muhriddin Halilov", "subject": "Ona tili", "audience": "abituriyentlar", "topics": "Barcha mavzular"}
    ai = FakeAI()
    with writer.for_brand(brandmod.text(ona, "Sinov kanal-1"), subject="Ona tili", stem=brandmod.is_stem(ona)):
        writer.write_post(client=ai)
        writer.write_quiz(client=ai)
    post_sys, quiz_sys = ai.systems
    for sys in (post_sys, quiz_sys):
        assert "«Ona tili» fani bo'yicha" in sys and "graph" not in sys and "\\frac" not in sys
        assert "Masala yoki savol" not in sys and "Ona tili: Barcha mavzular" in sys
    assert 'kind="none"' in post_sys

    mat = {"subject": "Matematika", "audience": "abituriyentlar"}
    ai = FakeAI()
    with writer.for_brand(brandmod.text(mat), subject="Matematika", stem=brandmod.is_stem(mat)):
        writer.write_post(client=ai)
    assert "kind=\"graph\"" in ai.systems[0] and "«Matematika» fani bo'yicha" in ai.systems[0]


def test_setup_commands_for_everyone_and_admin():
    from conftest import FakeTG
    tg = FakeTG()
    botmod.setup_commands(tg, ADMIN)
    everyone, admin = tg.sent("setMyCommands")
    names = [c["command"] for c in everyone["commands"]]
    assert "dizayn" in names and "kanallar" in names and "mijozlar" not in names
    assert everyone["scope"] == {"type": "all_private_chats"}
    assert admin["scope"] == {"type": "chat", "chat_id": ADMIN}
    assert {"mijozlar", "uzaytir"} <= {c["command"] for c in admin["commands"]}
    assert all(c["command"].islower() and len(c["description"]) <= 256 for c in admin["commands"])
