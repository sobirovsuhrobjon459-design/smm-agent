"""Instagram: ulash, akkaunt tahlili va target (reklama) yoqish. Meta API soxta: internetga chiqmaydi."""
import pytest

from agent import instagram as ig
from conftest import ADMIN, OWNER


class Resp:
    def __init__(self, data):
        self._data = data
        self.status_code = 200

    def json(self):
        return self._data


MEDIA = [
    {"id": "m1", "caption": "Logarifm qoidalari #matematika #dtm", "media_type": "CAROUSEL_ALBUM",
     "media_product_type": "FEED", "timestamp": "2026-12-10T14:00:00+0000", "permalink": "https://ig/p/1",
     "like_count": 120, "comments_count": 30},
    {"id": "m2", "caption": "Reels: 1 daqiqada kasrlar #matematika", "media_type": "VIDEO",
     "media_product_type": "REELS", "timestamp": "2026-12-12T09:00:00+0000", "permalink": "https://ig/p/2",
     "like_count": 300, "comments_count": 50},
    {"id": "m3", "caption": "Test", "media_type": "IMAGE", "media_product_type": "FEED",
     "timestamp": "2026-12-14T14:30:00+0000", "permalink": "https://ig/p/3", "like_count": 20, "comments_count": 2},
]


class FakeMeta:
    """requests.Session o'rniga: GET/POST so'rovlarini yozib boradi va oldindan berilgan javoblarni qaytaradi."""

    def __init__(self, fail_on=None, ads=True):
        self.calls = []
        self.fail_on = fail_on  # shu yo'lga POST xato qaytaradi
        self.ads = ads
        self.n = 0

    def _path(self, url):
        return url.split("/", 4)[4]

    def get(self, url, params=None, timeout=None):
        path = self._path(url)
        self.calls.append(("GET", path, params))
        if path == "me/accounts":
            return Resp({"data": [{"id": "P1", "name": "Ali ustoz",
                                   "instagram_business_account": {"id": "IG1", "username": "ali_ustoz"}}]})
        if path == "me/adaccounts":
            if not self.ads:
                return Resp({"error": {"message": "(#200) ads_management kerak"}})
            return Resp({"data": [{"id": "act_9", "name": "Ads", "currency": "USD", "account_status": 1}]})
        if path == "IG1":
            return Resp({"username": "ali_ustoz", "followers_count": 2000, "follows_count": 50, "media_count": 40})
        if path == "IG1/media":
            return Resp({"data": MEDIA})
        if path == "IG1/insights":
            return Resp({"data": [{"name": "reach", "total_value": {"value": 9000}}]})
        if path.endswith("/insights") and path.startswith("m"):
            return Resp({"data": [{"name": "reach", "values": [{"value": 1000}]},
                                  {"name": "saved", "values": [{"value": 10}]}]})
        if path.endswith("/insights"):
            return Resp({"data": [{"spend": "4.5", "reach": "3000", "impressions": "5000", "clicks": "40",
                                   "actions": [{"action_type": "post_engagement", "value": "210"}]}]})
        if path.startswith("m"):
            if params.get("fields") == "boost_eligibility_info":
                return Resp({"boost_eligibility_info": {"eligible_to_boost": path != "m3",
                                                        "boost_ineligible_reason": "Mualliflik musiqasi"}})
            return Resp({"caption": "Kasrlar", "permalink": f"https://ig/{path}"})
        return Resp({"status": "ACTIVE", "effective_status": "ACTIVE"})

    def post(self, url, data=None, timeout=None):
        path = self._path(url)
        self.calls.append(("POST", path, data))
        if self.fail_on and path.endswith(self.fail_on):
            return Resp({"error": {"message": "Invalid parameter", "error_user_msg": "Post reklama qilinmaydi"}})
        self.n += 1
        return Resp({"id": f"o{self.n}", "success": True})

    def posts(self):
        return [(p, d) for m, p, d in self.calls if m == "POST"]


@pytest.fixture
def meta(monkeypatch):
    fake = FakeMeta()
    real = ig.Meta.__init__

    def init(self, token, session=None):
        real(self, token, fake)
    monkeypatch.setattr(ig.Meta, "__init__", init)
    return fake


def private(text, mid=7):
    return {"update_id": 2, "message": {"message_id": mid, "from": {"id": OWNER, "first_name": "Ali"},
                                        "chat": {"id": OWNER, "type": "private"}, "text": text}}


def press(action, mid=50):
    return {"update_id": 1, "callback_query": {"id": "cq", "from": {"id": OWNER}, "data": action,
                                               "message": {"message_id": mid, "chat": {"id": OWNER}}}}


def connect(world):
    world.bot.handle(private("/instagram ulash SECRET_TOKEN"))


def buttons(world):
    """Oxirgi tugmali xabardagi callback_data'lar."""
    for p in reversed(world.tg.sent("sendMessage")):
        if p.get("reply_markup"):
            return [b["callback_data"] for row in p["reply_markup"]["inline_keyboard"] for b in row]
    return []


# --- sof funksiyalar ---

def test_stats_engagement_types_and_best_hours():
    data = {"profile": {"username": "a", "followers_count": 1000, "media_count": 3},
            "media": [dict(m, insights={"saved": 10, "reach": 1000}) for m in MEDIA]}
    st = ig.stats(data)
    assert st["analyzed"] == 3 and st["followers"] == 1000
    assert st["top"][0]["id"] == "m2" and st["top"][0]["engagement"] == 360
    assert st["er"] == pytest.approx((160 + 360 + 32) / 3 / 1000 * 100, abs=0.01)
    assert set(st["kinds"]) == {"Karusel", "Reels", "Rasm"}
    assert st["best_hours"][0] == "14:00"  # 09:00 UTC = 14:00 Toshkent, Reels eng faol
    assert st["hashtags"][0] == "matematika" and st["avg_reach"] == 1000


def test_minor_units_by_currency():
    assert ig.minor_units(5, "USD") == 500
    assert ig.minor_units(5000, "KRW") == 5000


def test_launch_creates_paused_then_activates(meta):
    info = ig.discover(ig.Meta("t"))
    assert info == {"ig_user_id": "IG1", "username": "ali_ustoz", "page_id": "P1", "page_name": "Ali ustoz",
                    "ad_account_id": "act_9", "currency": "USD"}
    res = ig.launch(ig.Meta("t"), info, "m1", daily=5, days=7, audience={"age_min": 16, "age_max": 24, "genders": []})
    paths = [p for p, _ in meta.posts()]
    assert paths == ["act_9/campaigns", "act_9/adsets", "act_9/adcreatives", "act_9/ads", "o4", "o2", "o1"]
    posts = dict(meta.posts()[:4])
    assert posts["act_9/campaigns"]["status"] == "PAUSED" and posts["act_9/ads"]["status"] == "PAUSED"
    assert posts["act_9/adsets"]["daily_budget"] == 500
    assert '"countries": ["UZ"]' in posts["act_9/adsets"]["targeting"]
    assert posts["act_9/adcreatives"]["source_instagram_media_id"] == "m1"
    assert posts["act_9/adcreatives"]["instagram_user_id"] == "IG1"
    assert all(d["status"] == "ACTIVE" for _, d in meta.posts()[4:])
    assert res["campaign_id"] == "o1" and res["ad_id"] == "o4"


def test_launch_failure_deletes_campaign_and_spends_nothing(meta):
    meta.fail_on = "adcreatives"
    info = ig.discover(ig.Meta("t"))
    with pytest.raises(ig.MetaError, match="reklama qilinmaydi"):
        ig.launch(ig.Meta("t"), info, "m1", daily=5, days=7, audience={})
    assert meta.posts()[-1] == ("o1", {"status": "DELETED", "access_token": "t"})
    assert not any(d.get("status") == "ACTIVE" for _, d in meta.posts())


def test_launch_rejects_huge_budget(meta):
    with pytest.raises(ig.MetaError):
        ig.launch(ig.Meta("t"), {"ad_account_id": "act_9"}, "m1", daily=1000, days=7, audience={})
    assert meta.posts() == []


# --- bot ---

def test_connect_deletes_token_message_and_hides_token(world, meta):
    connect(world)
    assert world.tg.sent("deleteMessage", chat_id=OWNER, message_id=7)
    t = world.db.get_tenant(world.t.id)
    assert t.meta["instagram"]["token"] == "SECRET_TOKEN" and t.meta["instagram"]["ad_account_id"] == "act_9"
    assert "SECRET_TOKEN" not in str(t.settings)
    assert "ali_ustoz" in world.tg.texts_to(OWNER)[-1]


def test_connect_without_ads_permission_still_allows_analysis(world, meta):
    meta.ads = False
    connect(world)
    assert "/target ishlamaydi" in world.tg.texts_to(OWNER)[-1]
    world.bot.handle(private("/target"))
    assert "Reklama hisobi ulanmagan" in world.tg.texts_to(OWNER)[-1]


def test_analysis_report(world, meta):
    connect(world)
    world.bot.handle(private("/tahlil"))
    texts = world.tg.texts_to(OWNER)
    report = next(x for x in texts if "tahlil</b>" in x)
    assert "2 000" in report and "ER:" in report and "qamrov 9000" in report
    assert "<statistika>" in world.ai.prompts[-1] and "ali_ustoz" in world.ai.prompts[-1]
    assert "/target" in texts[-1]


def test_target_needs_connection(world, meta):
    world.bot.handle(private("/target"))
    assert "Avval Instagram akkauntni ulang" in world.tg.texts_to(OWNER)[-1]


def test_target_flow_confirm_launch_and_stop(world, meta):
    connect(world)
    world.bot.handle(private("/target 5 7"))
    cbs = buttons(world)
    assert cbs[0] == "ig:p:m1:5:7:f" and all(len(c.encode()) <= 64 for c in cbs)
    world.bot.handle(press(cbs[1]))
    confirm = world.tg.texts_to(OWNER)[-1]
    assert "35 USD" in confirm and "16–24 yosh" in confirm and "pul yechila" in confirm
    ok = buttons(world)[0]
    assert ok == "ig:ok:m2:5:7:f:16:24:a" and not [p for p, _ in meta.posts()]  # tasdiqsiz pul sarflanmaydi
    world.bot.handle(press(ok, mid=60))
    assert [p for p, _ in meta.posts()][:4] == ["act_9/campaigns", "act_9/adsets", "act_9/adcreatives", "act_9/ads"]
    camps = world.db.get_tenant(world.t.id).meta["instagram"]["campaigns"]
    assert camps[-1]["campaign_id"] == "o1" and camps[-1]["media_id"] == "m2"
    assert any("Instagram reklama yoqildi" in x for x in world.tg.texts_to(ADMIN))
    # ikkinchi bosish: qayta yaratilmaydi
    n = len(meta.posts())
    world.bot.handle(press(ok, mid=60))
    assert len(meta.posts()) == n
    # holat va to'xtatish
    world.bot.handle(private("/target holat"))
    assert "sarf 4.5" in world.tg.texts_to(OWNER)[-1]
    assert "ig:stop:o1" in buttons(world)
    world.bot.handle(press("ig:stop:o1"))
    assert meta.posts()[-1] == ("o1", {"status": "PAUSED", "access_token": "SECRET_TOKEN"})


def test_target_ineligible_post(world, meta):
    connect(world)
    world.bot.handle(press("ig:p:m3:3:5:f"))
    note = world.tg.sent("answerCallbackQuery")[-1]["text"]
    assert "Mualliflik musiqasi" in note


def test_stop_unknown_campaign_refused(world, meta):
    connect(world)
    world.bot.handle(press("ig:stop:999"))
    assert world.tg.sent("answerCallbackQuery")[-1]["text"] == "Kampaniya topilmadi"
    assert not [p for p, _ in meta.posts()]


def test_disconnect(world, meta):
    connect(world)
    world.bot.handle(private("/instagram uzish"))
    assert world.db.get_tenant(world.t.id).meta["instagram"] == {}
    world.bot.handle(private("/tahlil"))
    assert "Avval Instagram" in world.tg.texts_to(OWNER)[-1]


# --- panel (Mini App) ---

@pytest.fixture
def panel(world):
    from concurrent.futures import ThreadPoolExecutor
    from agent import webapp
    return webapp.Panel(world.bot, world.db, ThreadPoolExecutor(1))


def test_panel_connect_never_returns_token(world, meta, panel):
    code, d = panel.handle(OWNER, "GET", "/api/instagram", None)
    assert code == 200 and d["connected"] is False and "ads_management" in d["permissions"]
    assert panel.handle(OWNER, "POST", "/api/instagram/connect", {"token": ""})[0] == 400
    code, d = panel.handle(OWNER, "POST", "/api/instagram/connect", {"token": "SECRET_TOKEN"})
    assert code == 200 and d["username"] == "ali_ustoz" and d["ad_account"] == "act_9"
    for path in ("/api/instagram", "/api/summary"):
        assert "SECRET_TOKEN" not in str(panel.handle(OWNER, "GET", path, None)[1])
    assert panel.handle(999, "GET", "/api/instagram", None)[0] == 400  # kanali yo'q odam


def test_panel_analysis_and_media(world, meta, panel):
    assert panel.handle(OWNER, "POST", "/api/instagram/analysis", {})[0] == 400  # ulanmagan
    panel.handle(OWNER, "POST", "/api/instagram/connect", {"token": "T"})
    code, d = panel.handle(OWNER, "POST", "/api/instagram/analysis", {})
    assert code == 200 and d["stats"]["followers"] == 2000 and d["advice"] and d["grade"]
    code, d = panel.handle(OWNER, "GET", "/api/instagram/media", None)
    assert [m["id"] for m in d["media"]] == ["m1", "m2", "m3"] and d["media"][1]["type"] == "Reels"


def test_panel_target_requires_confirm_and_runs_once(world, meta, panel):
    panel.handle(OWNER, "POST", "/api/instagram/connect", {"token": "T"})
    code, aud = panel.handle(OWNER, "POST", "/api/instagram/audience", {"media_id": "m2"})
    assert code == 200 and aud["age_min"] == 16 and aud["currency"] == "USD"
    assert panel.handle(OWNER, "POST", "/api/instagram/audience", {"media_id": "m3"})[0] == 400  # musiqa
    body = {"media_id": "m2", "daily": 5, "days": 7, "goal": "faollik", "age_min": 18, "age_max": 30,
            "gender": "female", "nonce": "abc"}
    assert panel.handle(OWNER, "POST", "/api/instagram/launch", body)[0] == 400  # confirm yo'q
    assert not meta.posts()
    code, d = panel.handle(OWNER, "POST", "/api/instagram/launch", {**body, "confirm": True})
    assert code == 200 and d["campaign_id"] == "o1"
    adset = dict(meta.posts())["act_9/adsets"]
    assert '"genders": [2]' in adset["targeting"] and '"age_max": 30' in adset["targeting"]
    n = len(meta.posts())
    code, d = panel.handle(OWNER, "POST", "/api/instagram/launch", {**body, "confirm": True})
    assert code == 400 and "allaqachon" in d["error"] and len(meta.posts()) == n
    code, d = panel.handle(OWNER, "GET", "/api/instagram/campaigns", None)
    assert d["campaigns"][0]["id"] == "o1" and d["campaigns"][0]["spend"] == 4.5
    code, d = panel.handle(OWNER, "POST", "/api/instagram/campaign", {"id": "o1", "active": False})
    assert code == 200 and meta.posts()[-1][1]["status"] == "PAUSED"
    assert panel.handle(OWNER, "POST", "/api/instagram/campaign", {"id": "777", "active": False})[0] == 400
