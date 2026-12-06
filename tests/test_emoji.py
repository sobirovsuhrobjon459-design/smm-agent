"""Premium emoji: to'plamni saqlash, postlarga qo'llash, kanal rad etsa oddiy emoji."""
from agent import emoji as em
from agent.telegram_api import TelegramError
from conftest import CHANNEL, OWNER, make_tenant
from test_bot import text_msg

FIRE, CHECK = "5420315771991497307", "5368324170671202286"


def premium_msg(text: str, ids: list[str], prefix: str = "") -> dict:
    """Telegram'dagi kabi xabar: har bir emoji custom_emoji entity (ofsetlar UTF-16 da)."""
    full, ents, off = prefix, [], len(prefix.encode("utf-16-le")) // 2
    for ch, cid in zip(text, ids):
        n = len(ch.encode("utf-16-le")) // 2
        ents.append({"type": "custom_emoji", "offset": off, "length": n, "custom_emoji_id": cid})
        full += ch
        off += n
    msg = text_msg(full)
    msg["message"]["entities"] = ([{"type": "bot_command", "offset": 0, "length": 6}] if prefix else []) + ents
    return msg


def test_parse_utf16_offsets_and_only_custom():
    text = "a🔥 ✅"
    ents = [{"type": "custom_emoji", "offset": 1, "length": 2, "custom_emoji_id": FIRE},
            {"type": "custom_emoji", "offset": 4, "length": 1, "custom_emoji_id": CHECK}]
    assert em.from_message(text, ents) == {"🔥": FIRE, "✅": CHECK}
    assert not em.only_custom(text, ents)
    assert em.only_custom("🔥 ✅", [{**ents[0], "offset": 0}, {**ents[1], "offset": 3}])
    assert not em.only_custom("salom", None)


def test_apply_replaces_text_but_not_tags_code_or_existing():
    m = {"✅": CHECK, "❤️": FIRE}
    html = '✅ <b>Javob ✅</b> <a href="https://x.uz/✅">ha</a> <code>✅</code> ❤ ' \
           f'<tg-emoji emoji-id="{FIRE}">✅</tg-emoji>'
    out = em.apply(html, m)
    assert out.count(f'emoji-id="{CHECK}"') == 2  # matndagi ikkitasi; havola, code va mavjud tg-emoji tegilmaydi
    assert 'href="https://x.uz/✅"' in out and "<code>✅</code>" in out
    assert f'<tg-emoji emoji-id="{FIRE}">❤</tg-emoji>' in out  # ❤ va ❤️ bir xil
    assert em.strip(out) == html.replace(f'<tg-emoji emoji-id="{FIRE}">✅</tg-emoji>', "✅")
    assert em.apply("✅", {}) == "✅" and em.apply("✅", {"<b>": "1"}) == "✅"


def test_emoji_command_saves_for_all_owner_channels(world):
    second = make_tenant(world.db, channel=-4004)
    world.bot.handle(premium_msg("🔥✅", [FIRE, CHECK], prefix="/emoji "))
    for tid in (world.t.id, second.id):
        assert world.db.get_tenant(tid).settings["emoji"] == {"🔥": FIRE, "✅": CHECK}
    reply = world.tg.sent("sendMessage", chat_id=OWNER)[-1]["text"]
    assert "2 ta premium emoji saqlandi" in reply and f'<tg-emoji emoji-id="{FIRE}">🔥</tg-emoji>' in reply
    # faqat premium emojidan iborat oddiy xabar ham qo'shiladi
    world.bot.handle(premium_msg("📌", ["777"]))
    assert world.db.get_tenant(world.t.id).settings["emoji"]["📌"] == "777"
    world.bot.handle(text_msg("/emoji tozalash"))
    assert world.db.get_tenant(second.id).settings["emoji"] == {}


def test_post_uses_premium_and_falls_back_in_channel(world, monkeypatch):
    from agent import writer
    world.db.merge_json(world.t.id, "settings", {"emoji": {"✅": CHECK}})
    t = world.db.get_tenant(world.t.id)
    monkeypatch.setattr(writer, "write_post", lambda **k: {"text": "✅ Yechim tayyor", "image": {"kind": "none"}})
    world.bot.send_draft(t)
    assert f'<tg-emoji emoji-id="{CHECK}">✅</tg-emoji>' in world.tg.sent("sendMessage", chat_id=OWNER)[-1]["text"]

    real = world.tg.call

    def refuse(method, **p):  # kanal premium emojini rad etadi
        if p.get("chat_id") == CHANNEL and "tg-emoji" in str(p.get("text", "")):
            raise TelegramError("Bad Request: custom emoji not allowed")
        return real(method, **p)
    world.tg.call = refuse
    world.bot.auto_post(t, "post")
    assert world.tg.sent("sendMessage", chat_id=CHANNEL)[-1]["text"] == "✅ Yechim tayyor"


def test_publish_retries_without_custom_entities(world):
    ents = [{"type": "custom_emoji", "offset": 0, "length": 1, "custom_emoji_id": CHECK},
            {"type": "bold", "offset": 2, "length": 3}]
    real = world.tg.call

    def refuse(method, **p):
        if p.get("chat_id") == CHANNEL and em.has_custom(p.get("entities")):
            raise TelegramError("Bad Request: custom emoji not allowed")
        return real(method, **p)
    world.tg.call = refuse
    world.bot.publish(world.t, [{"type": "text", "text": "✅ Ha", "entities": ents}])
    assert world.tg.sent("sendMessage", chat_id=CHANNEL)[-1]["entities"] == [ents[1]]


def test_brand_prompt_lists_favourite_emoji(world):
    from agent import writer
    world.db.merge_json(world.t.id, "settings", {"emoji": {"✅": CHECK, "🔥": FIRE}})
    with world.bot.using(world.db.get_tenant(world.t.id)):
        assert "Sevimli emojilar" in writer._ctx.get()["brand"] and "✅ 🔥" in writer._ctx.get()["brand"]
