"""Soxta Telegram va soxta Claude: testlar internetga chiqmaydi va pul sarflamaydi."""
import json
from types import SimpleNamespace

import pytest

from agent import bot as botmod, config, db as dbmod
from agent.telegram_api import Telegram, TelegramError

ADMIN = 111        # platforma egasi
OWNER = 222        # o'qituvchi (kanal egasi)
CHANNEL = -1001    # o'qituvchi kanali
GROUP = -2002      # kanalning izohlar guruhi
BOT_ID = 42
NO_IMAGE = {"kind": "none", "title": "", "lines": [], "functions": [], "x_min": -5, "x_max": 5}
QUIZ = {"topic": "Logarifm", "hashtag": "logarifm", "question": r"$\log_{2} 8 = ?$",
        "options": ["$2$", "$3$", "$4$", "$8$"], "poll_options": ["2", "3", "4", "8"],
        "correct": 1, "explanation": "2³ = 8, demak javob 3."}
BRAND = {"name": "Ali ustoz", "subject": "Matematika", "audience": "abituriyentlar", "tone": "samimiy"}


class FakeAI:
    """Soxta Claude: structured output so'ralsa, sxemaga mos JSON qaytaradi."""

    def __init__(self):
        self.prompts, self.kwargs, self.systems = [], [], []
        self.messages = self
        self.beta = SimpleNamespace(messages=self)
        self.image = NO_IMAGE
        self.verify = [1]
        self.audience = {"age_min": 16, "age_max": 24, "gender": "all", "reason": "Abituriyentlar"}
        self.reply = {"reply": True, "escalate": False, "text": "<b>Javob</b>"}

    def create(self, **kw):
        content = kw["messages"][0]["content"]
        self.prompts.append(content if isinstance(content, str) else content[-1]["text"])
        self.kwargs.append(kw)
        self.systems.append(kw.get("system", ""))
        props = kw.get("output_config", {}).get("format", {}).get("schema", {}).get("properties", {})
        if "image" in props:
            text = json.dumps({"text": f"<b>Post {len(self.prompts)}</b>", "image": self.image})
        elif "poll_options" in props:
            text = json.dumps(QUIZ)
        elif "answer" in props:
            ans = self.verify.pop(0) if len(self.verify) > 1 else self.verify[0]
            text = json.dumps({"working": "...", "answer": ans})
        elif "age_min" in props:
            text = json.dumps(self.audience)
        elif "escalate" in props:
            text = json.dumps(self.reply)
        else:
            text = f"<b>Matn {len(self.prompts)}</b>"
        return SimpleNamespace(stop_reason="end_turn", content=[SimpleNamespace(type="text", text=text)],
                               usage=SimpleNamespace(input_tokens=1000, output_tokens=500))


class FakeTG:
    def __init__(self, fail=None, chats=None, members=None):
        self.calls = []
        self.fail = fail or {}
        self.chats = chats or {}      # getChat natijalari
        self.members = members or {}  # getChatMember natijalari (chat_id bo'yicha)
        self.mid = 100
        self.downloads = []

    def call(self, method, **p):
        self.calls.append((method, p))
        if method in self.fail:
            raise TelegramError(self.fail[method])
        if method == "getMe":
            return {"id": BOT_ID, "username": "smmaiagent"}
        if method == "getChat":
            return self.chats.get(p["chat_id"], {"id": p["chat_id"]})
        if method == "getChatMember":
            return self.members.get(p["chat_id"], {"status": "administrator", "can_post_messages": True})
        self.mid += 1
        return {"message_id": self.mid}

    fail_poll_media = False  # True: Telegram rasmli so'rovnomani rad etgandek

    def call_files(self, method, files, **p):
        assert all(f[1][:8] == b"\x89PNG\r\n\x1a\n" for f in files.values())
        if method == "sendPoll" and self.fail_poll_media:
            self.calls.append((method + "!", p))
            raise TelegramError("sendPoll: Bad Request: media not supported")
        return self.call(method, _file=True, **p)

    def download(self, file_id):
        self.downloads.append(file_id)
        return b"\xff\xd8\xff" + b"0" * 20

    send_html = Telegram.send_html
    edit_html = Telegram.edit_html
    send_photo = Telegram.send_photo

    def methods(self):
        return [m for m, _ in self.calls]

    def sent(self, method, **match):
        return [p for m, p in self.calls if m == method and all(p.get(k) == v for k, v in match.items())]

    def texts_to(self, chat_id):
        return [p.get("text", "") for p in self.sent("sendMessage", chat_id=chat_id)]


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    for name in ("CLAUDE_MODEL", "REPLY_MODEL", "DATABASE_URL", "PUBLIC_URL", "RENDER_EXTERNAL_URL",
                 "TELEGRAM_CHANNEL_ID", "HISTORY_URL"):
        monkeypatch.delenv(name, raising=False)


@pytest.fixture
def db(tmp_path):
    # Fayldagi baza: har bir oqim o'z ulanishini oladi (Postgres'dagidek). Xotiradagi "sqlite://"
    # bitta ulanishni hamma oqimlarga bo'lishadi va bir oqim boshqasining yozuvini bekor qilib yuborardi.
    d = dbmod.DB(f"sqlite:///{tmp_path / 'test.db'}")
    dbmod.reset(d)
    yield d
    dbmod.reset(None)


def make_tenant(db, owner=OWNER, channel=CHANNEL, group=GROUP, brand=BRAND, settings=None, username="kanal"):
    t, _ = db.link_channel(channel, owner, "Ali", username, "Ali ustoz kanali", group_id=group)
    if brand:
        t = db.save_brand(t.id, dict(brand))
    if settings:
        t = db.merge_json(t.id, "settings", settings)
    return t


@pytest.fixture
def world(db):
    """Bot + bitta faol mijoz."""
    tg, ai = FakeTG(), FakeAI()
    b = botmod.Bot(tg, db, ADMIN, username="smmaiagent", public_url="https://srv.example", ai=ai)
    t = make_tenant(db)
    return SimpleNamespace(bot=b, tg=tg, ai=ai, db=db, t=t)
