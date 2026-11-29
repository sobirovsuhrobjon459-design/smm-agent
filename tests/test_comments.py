"""Izohlarga javob (ko'p mijozli)."""
import pytest

from agent import comments
from conftest import BOT_ID, CHANNEL, GROUP, OWNER, make_tenant

GROUP_CHAT = {"id": GROUP, "type": "supergroup", "title": "Chat"}
CHANNEL_CHAT = {"id": CHANNEL, "type": "channel", "username": "kanal"}


def make(world, **kw):
    return comments.Commenter(world.bot, world.db, BOT_ID, **kw)


def post(mid=10, channel_mid=500, text="Bugungi masala: 2x + 3 = 11", group=GROUP_CHAT, channel=CHANNEL_CHAT, **extra):
    return {"message_id": mid, "chat": group, "is_automatic_forward": True, "sender_chat": channel,
            "forward_origin": {"type": "channel", "chat": channel, "message_id": channel_mid}, "text": text, **extra}


def comment(text="x nechiga teng?", reply=None, uid=7, mid=20, thread=10, group=GROUP_CHAT, **extra):
    return {"message_id": mid, "chat": group, "from": {"id": uid, "first_name": "Ali"}, "text": text,
            "message_thread_id": thread, "reply_to_message": reply if reply is not None else post(group=group),
            **extra}


def test_answers_question_with_tenant_brand_and_logs_it(world):
    c = make(world)
    assert c.handle(comment()) == "replied"
    sent, = world.tg.sent("sendMessage", chat_id=GROUP)
    assert sent["reply_parameters"]["message_id"] == 20
    assert "2x + 3 = 11" in world.ai.prompts[0] and "Ali ustoz" in world.ai.systems[0]
    logged, = world.db.replies(world.t.id)
    assert logged["status"] == "replied" and logged["comment"] == "x nechiga teng?"
    assert world.db.cost_since("2000-01-01", world.t.id) > 0


def test_quiz_details_come_from_post_table(world):
    world.db.finish_post(None, world.t.id, kind="test", preview="Test", mids=[500, 501],
                         details={"togri_javob": "B"})
    make(world).handle(comment("Javob B", reply=post(channel_mid=501, text=None, poll={"question": "?", "options": []})))
    assert '"togri_javob": "B"' in world.ai.prompts[0]


def test_unknown_group_is_linked_through_channel_post(world):
    world.db.update_tenant(world.t.id, group_id=None)
    c = make(world)
    assert c.handle(post()) == "root"
    assert world.db.get_tenant(world.t.id).group_id == GROUP


def test_other_tenants_groups_and_inactive_tenants_are_ignored(world, db):
    other_group = {"id": -9, "type": "supergroup"}
    c = make(world)
    assert c.handle(comment(group=other_group, reply=post(group=other_group, channel={"id": -8}))) is None
    db.update_tenant(world.t.id, removed=True)
    assert c.handle(comment()) is None
    assert not world.ai.prompts


def test_two_tenants_get_their_own_brand(world, db):
    t2 = make_tenant(db, owner=333, channel=-3003, group=-4004,
                     brand={"name": "Fizik", "subject": "Fizika", "audience": "maktab"}, username="fiz")
    g2, ch2 = {"id": -4004, "type": "supergroup"}, {"id": -3003, "type": "channel"}
    c = make(world)
    c.handle(comment(group=g2, reply=post(group=g2, channel=ch2)))
    assert "Fan: Fizika" in world.ai.systems[-1] and "Fan: Matematika" not in world.ai.systems[-1]
    assert world.db.replies(t2.id) and not world.db.replies(world.t.id)


def test_skips_thanks_owner_bots_and_side_talk(world):
    c = make(world)
    assert c.handle(comment("Rahmat ustoz!")) == "skip"
    assert c.handle(comment("👍🔥")) == "skip"
    assert c.handle(comment("savol", uid=OWNER)) is None
    assert c.handle(comment("savol", **{"from": {"id": 9, "is_bot": True}})) is None
    assert c.handle(comment("men ham", reply={"message_id": 21, "from": {"id": 8}}, mid=22)) is None
    assert not world.ai.prompts


def test_follow_up_to_bot_reply_keeps_post_context(world):
    c = make(world)
    assert c.handle(post()) == "root"
    bot_reply = {"message_id": 30, "from": {"id": BOT_ID, "is_bot": True}, "text": "x = 4"}
    assert c.handle(comment("nega 4?", reply=bot_reply, mid=31)) == "replied"
    assert "2x + 3 = 11" in world.ai.prompts[0] and "x = 4" in world.ai.prompts[0]


def test_photos_are_shown_to_claude(world):
    root = post(text=None, caption="Formula", photo=[{"file_id": "p1", "width": 320, "height": 320},
                                                       {"file_id": "p2", "width": 1280, "height": 1280}])
    msg = comment(text=None, reply=root, photo=[{"file_id": "c1", "width": 800, "height": 600},
                                                 {"file_id": "c2", "width": 2560, "height": 1920}])
    assert make(world).handle(msg) == "replied"
    assert world.tg.downloads == ["p2", "c1"]


def test_escalation_goes_to_tenant_owner(world):
    world.ai.reply = {"reply": True, "escalate": True, "text": "Ustoz o'zi javob beradi"}
    make(world).handle(comment("Kurs narxi qancha?", mid=25))
    note = world.tg.texts_to(OWNER)[-1]
    assert "Kurs narxi" in note and "https://t.me/c/2002/25?thread=10" in note
    assert world.db.replies(world.t.id)[0]["status"] == "escalated"


def test_settings_switch_and_limits(world, db):
    c = make(world, clock=lambda: 1000.0)
    db.merge_json(world.t.id, "settings", {"replies": False})
    assert c.handle(comment()) == "off"
    db.merge_json(world.t.id, "settings", {"replies": True, "reply_limit": 2})
    assert [c.handle(comment(f"savol {i}", uid=100 + i, mid=40 + i)) for i in range(3)] == ["replied", "replied", "limit"]
    assert sum("chegarasi" in x for x in world.tg.texts_to(OWNER)) == 1
    db.merge_json(world.t.id, "settings", {"reply_limit": 100})
    res = [c.handle(comment(f"yana savol {i}", mid=60 + i)) for i in range(comments.USER_LIMIT + 1)]
    assert res[-1] == "limit" and res.count("replied") == comments.USER_LIMIT


def test_ignores_private_chats(world):
    assert make(world).handle({**comment(), "chat": {"id": 7, "type": "private"}}) is None
