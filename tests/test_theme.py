"""Rasm dizaynini tanlash: har bir kanal o'z uslubida, botda /dizayn va panelda."""
from agent import config, images, schedule
from conftest import OWNER, QUIZ
from test_bot import press, text_msg


def test_theme_list_matches_images():
    assert list(config.CARD_THEMES)[:5] == ["daftar", "oq", "krem", "pastel", "tun"]
    assert len(config.CARD_THEMES) == 15
    assert set(config.CARD_THEMES) == set(images.THEMES)
    for code in config.CARD_THEMES:
        png = images.preview_png(code)
        assert png.startswith(b"\x89PNG") and images.preview_png(code) is png  # xotirada saqlanadi


def test_settings_accept_only_known_themes():
    assert schedule.clean({"card_theme": "oq"}) == {"card_theme": "oq"}
    assert schedule.clean({"card_theme": "qizil"}) == {}
    assert "card_theme" not in schedule.effective({})


def test_default_theme_follows_env(monkeypatch):
    monkeypatch.delenv("CARD_THEME", raising=False)
    assert images.default_theme() == "daftar"
    monkeypatch.setenv("CARD_THEME", "tun")
    assert images.default_theme() == "tun" and images.theme() is images.THEMES["tun"]
    assert images.theme("oq") is images.THEMES["oq"]  # kanal tanlovi ustun


def test_tenant_theme_is_used_for_cards(world, monkeypatch):
    used = []
    real = images.quiz_card
    monkeypatch.setattr(images, "quiz_card", lambda *a, **k: used.append(k.get("theme_name")) or real(*a, **k))
    world.ai.verify = [QUIZ["correct"]]
    world.bot.auto_post(world.t, "test")
    world.db.merge_json(world.t.id, "settings", {"card_theme": "pastel"})
    world.bot.auto_post(world.db.get_tenant(world.t.id), "test")
    assert used == [None, "pastel"]


def test_design_command_and_buttons(world):
    b, tg, db = world.bot, world.tg, world.db
    b.handle(text_msg("/dizayn"))
    albums = tg.sent("sendMediaGroup", chat_id=OWNER)  # Telegram albomida ko'pi bilan 10 ta rasm
    assert [len(a["media"]) for a in albums] == [10, 5]
    assert albums[1]["media"][0]["caption"].startswith("11. ")
    kb = tg.sent("sendMessage", chat_id=OWNER)[-1]["reply_markup"]["inline_keyboard"]
    assert kb[0][0]["text"].startswith("✅ ")  # standart: daftar
    assert [len(r) for r in kb] == [2] * 7 + [1]  # ikki ustun
    b.handle(press(f"th:{world.t.id}:tun"))
    assert db.get_tenant(world.t.id).settings["card_theme"] == "tun"
    b.handle(press(f"th:{world.t.id}:oq", uid=999))  # boshqa odam o'zgartira olmaydi
    b.handle(press(f"th:{world.t.id}:yoq"))
    assert db.get_tenant(world.t.id).settings["card_theme"] == "tun"
