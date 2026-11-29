"""Soxta Telegram va soxta Claude: testlar internetga chiqmaydi va pul sarflamaydi."""
import json
from types import SimpleNamespace

import pytest

from agent import config, settings, store
from agent.telegram_api import Telegram, TelegramError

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
        self.reply = {"reply": True, "escalate": False, "text": "<b>Javob</b>"}

    def create(self, **kw):
        content = kw["messages"][0]["content"]
        self.prompts.append(content if isinstance(content, str) else content[-1]["text"])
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
        elif "escalate" in props:
            text = json.dumps(self.reply)
        else:
            text = f"<b>Matn {len(self.prompts)}</b>"
        return SimpleNamespace(stop_reason="end_turn", content=[SimpleNamespace(type="text", text=text)])


class FakeTG:
    def __init__(self, fail=None):
        self.calls = []
        self.fail = fail or {}
        self.mid = 100
        self.downloads = []

    def call(self, method, **p):
        self.calls.append((method, p))
        if method in self.fail:
            raise TelegramError(self.fail[method])
        self.mid += 1
        return {"message_id": self.mid}

    def call_files(self, method, files, **p):
        assert files["photo"][1][:8] == b"\x89PNG\r\n\x1a\n"
        return self.call(method, _file=True, **p)

    def download(self, file_id):
        self.downloads.append(file_id)
        return b"\xff\xd8\xff" + b"0" * 20  # JPEG boshlanishi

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
    for name in ("HISTORY_URL", "CLAUDE_MODEL", "REPLY_MODEL", "REPLY_DAILY_LIMIT", "AUTO_PLAN", "DATABASE_URL",
                 "PUBLIC_URL", "RENDER_EXTERNAL_URL"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("TELEGRAM_CHANNEL_ID", "@kanal")
    store.reset(store.MemoryStore())
    settings.reset(settings.Settings())  # Telegram'siz: sozlamalar xotirada
    yield
    store.reset(None)
    settings.reset(None)


def history_lines():
    path = config.HISTORY_FILE
    return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines()] if path.exists() else []
