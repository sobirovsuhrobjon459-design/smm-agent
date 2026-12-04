"""Platforma egasining o'z kanallari: obunasiz ulash, cheksiz ishlash va uzish."""
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta

import pytest

from agent import billing, db as dbmod, webapp
from agent.scheduler import Scheduler
from conftest import ADMIN, BRAND, OWNER, FakeTG, make_tenant
from test_bot import membership, press, text_msg
from test_billing import FakeBot as PanelBot

OWN_CHANNEL = -7007


@pytest.fixture(autouse=True)
def admin_env(monkeypatch):
    monkeypatch.setenv("TELEGRAM_ADMIN_ID", str(ADMIN))


def test_owner_channel_needs_no_subscription(db):
    t = make_tenant(db, owner=ADMIN, channel=OWN_CHANNEL)
    assert t.is_owner and t.status == "owner" and t.trial_until is None
    far = dbmod.now() + timedelta(days=3650)
    assert t.is_active(far)  # muddat yo'q
    assert billing.limits(db, t)["posts_per_day"] == billing.UNLIMITED["posts_per_day"]
    client = make_tenant(db)  # oddiy mijoz avvalgidek sinovda
    assert not client.is_owner and client.status == "trial" and not client.is_active(far)


def test_owner_channel_cannot_be_ordered_and_gets_no_reminders(db):
    t = make_tenant(db, owner=ADMIN, channel=OWN_CHANNEL)
    db.update_tenant(t.id, trial_until=dbmod.now() - timedelta(days=1))  # eski sinov tugagan bo'lsa ham
    t = db.get_tenant(t.id)
    assert t.is_active()
    panel = webapp.Panel(PanelBot(), db, ThreadPoolExecutor(1))
    code, res = panel.handle(ADMIN, "POST", "/api/order", {"plan": "start", "months": 1})
    assert code == 400 and "obuna kerak emas" in res["error"]
    code, s = panel.handle(ADMIN, "GET", "/api/summary", None)
    assert s["tenant"]["status"] == "owner" and s["tenant"]["until"] is None and s["billing"]["owner"] is True
    bot = PanelBot()
    bot.calls = []
    bot.auto_post = lambda *a, **k: None
    Scheduler(bot, db, ThreadPoolExecutor(1)).tick()
    assert bot.notes == []  # "obuna tugadi" eslatmasi yo'q


def test_owner_links_channel_without_trial_message(world):
    world.bot.handle(membership({"id": OWN_CHANNEL, "type": "channel", "title": "Sukhrobmath"}, "administrator",
                                who=ADMIN))
    msg = world.tg.texts_to(ADMIN)[0]
    assert "obunasiz" in msg and "bepul sinov" not in msg
    assert not any("Yangi mijoz" in x for x in world.tg.texts_to(ADMIN))


def test_channels_command_adds_and_removes_with_confirmation(world):
    b, tg, db = world.bot, world.tg, world.db
    own = make_tenant(db, owner=ADMIN, channel=OWN_CHANNEL, group=None)
    b.handle(text_msg("/kanallar", uid=ADMIN))
    sent = tg.sent("sendMessage", chat_id=ADMIN)[-1]
    rows = sent["reply_markup"]["inline_keyboard"]
    assert rows[0][0]["callback_data"] == f"rm:{own.id}" and "startchannel" in rows[-1][0]["url"]
    assert "Egasi" in sent["text"]

    b.handle(press(f"rm:{own.id}", uid=ADMIN))  # avval tasdiqlash so'raladi
    assert not db.get_tenant(own.id).removed
    b.handle(press(f"rm:{world.t.id}", uid=ADMIN))  # boshqaning kanalini uzib bo'lmaydi
    assert not db.get_tenant(world.t.id).removed
    b.handle(press(f"rmok:{own.id}", uid=ADMIN))
    assert db.get_tenant(own.id).removed
    assert ("leaveChat", {"chat_id": OWN_CHANNEL}) in tg.calls
    # qayta ulansa, yana egasi rejimida davom etadi
    b.handle(membership({"id": OWN_CHANNEL, "type": "channel", "title": "Sukhrobmath"}, "administrator", who=ADMIN))
    t = db.get_tenant(own.id)
    assert not t.removed and t.status == "owner" and t.brand == BRAND


def test_client_channels_command_still_works(world):
    world.bot.handle(text_msg("/kanallar"))
    assert "Kanallarim" in world.tg.texts_to(OWNER)[-1]
