from agent import check
from agent.telegram_api import TelegramError


class TG:
    def __init__(self, token, member=None, bad=()):
        self.sent = []
        self.member = member or {"status": "administrator", "can_post_messages": True}
        self.bad = bad

    def call(self, method, **p):
        if method in self.bad:
            raise TelegramError(f"{method}: Bad Request")
        if method == "getMe":
            return {"id": 5, "username": "sukhrob_bot"}
        if method == "getChat":
            return {"title": "Sukhrobmath"}
        if method == "getChatMember":
            return self.member
        if method == "sendMessage":
            self.sent.append(p)
        return {}


def env(**over):
    e = {"TELEGRAM_BOT_TOKEN": "t", "TELEGRAM_ADMIN_ID": "123", "TELEGRAM_CHANNEL_ID": "@k"}
    e.update(over)
    return e


def test_all_good_sends_report_and_flags_missing_key():
    made = []
    lines = check.run(env(), tg_factory=lambda t: made.append(TG(t)) or made[-1])
    text = "\n".join(lines)
    assert "❌ ANTHROPIC_API_KEY" in text and "@sukhrob_bot" in text and "post joylay oladi" in text
    assert made[0].sent and made[0].sent[0]["chat_id"] == 123


def test_bot_not_admin_and_bad_admin_id():
    lines = check.run(env(TELEGRAM_ADMIN_ID="@me"),
                      tg_factory=lambda t: TG(t, member={"status": "member"}))
    text = "\n".join(lines)
    assert "admin emas" in text and "faqat raqam" in text


def test_bad_token_stops_early():
    lines = check.run(env(), tg_factory=lambda t: TG(t, bad=("getMe",)))
    assert "noto‘g‘ri" in lines[-1]
