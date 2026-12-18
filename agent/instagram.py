"""Instagram: akkaunt tahlili va target (reklama) yoqish. Meta Graph API va Marketing API orqali.

Egasi Meta'dan kirish tokenini oladi (Facebook Login: Instagram Business/Creator akkaunti Facebook sahifaga ulangan
bo'lishi kerak) va botga `/instagram ulash <token>` deb yuboradi. Token kanal egasining barcha kanallari uchun
tenant.meta["instagram"] ichida saqlanadi (panelga chiqmaydi).

Reklama pul sarflaydi: shuning uchun target faqat egasi tasdiqlash tugmasini bosgandan keyin yoqiladi. Avval barcha
obyektlar PAUSED holatda yaratiladi, oxirida birdaniga ACTIVE qilinadi: o'rtada xato bo'lsa, hech narsa ishlamaydi.
"""
import json
import os
import re
from collections import Counter
from datetime import datetime, timedelta, timezone

import requests

from . import config

GRAPH = "https://graph.facebook.com"
MEDIA_FIELDS = "id,caption,media_type,media_product_type,timestamp,permalink,like_count,comments_count"
MEDIA_METRICS = "reach,saved,shares,views,total_interactions"
ACCOUNT_METRICS = "reach,views,accounts_engaged,total_interactions,profile_links_taps"
PERMISSIONS = ("instagram_basic, instagram_manage_insights, pages_show_list, pages_read_engagement, "
               "ads_management, business_management")
# Meta'da "sent"siz valyutalar: byudjet shu valyutalarda 1 ga, qolganlarida 100 ga ko'paytiriladi
ZERO_DECIMAL = {"CLP", "COP", "CRC", "HUF", "ISK", "IDR", "JPY", "KRW", "PYG", "TWD", "VND"}
GOALS = {
    # kod: (nomi, kampaniya maqsadi, optimallashtirish, destination_type)
    "faollik": ("Faollik (layk, izoh, saqlash)", "OUTCOME_ENGAGEMENT", "POST_ENGAGEMENT", "ON_POST"),
    "qamrov": ("Qamrov (ko'proq odam ko'rsin)", "OUTCOME_AWARENESS", "REACH", None),
}
METRIC_NAMES = {"reach": "qamrov", "views": "ko'rishlar", "accounts_engaged": "faol odamlar",
                "total_interactions": "reaksiyalar", "profile_links_taps": "profil havolalari"}
MAX_DAILY = 100      # bitta kampaniya uchun kunlik byudjet chegarasi (valyuta birligida)
MAX_DAYS = 30


class MetaError(RuntimeError):
    pass


def api_version() -> str:
    return os.environ.get("META_API_VERSION", "").strip() or "v26.0"


class Meta:
    """Graph API uchun kichik o'ram. Token xato matnlariga chiqmaydi."""

    def __init__(self, token: str, session=None):
        self.token = token
        self._http = session or requests.Session()

    def _url(self, path: str) -> str:
        return f"{GRAPH}/{api_version()}/{path.lstrip('/')}"

    @staticmethod
    def _result(resp):
        try:
            data = resp.json()
        except ValueError:
            raise MetaError(f"Meta: HTTP {resp.status_code}")
        if isinstance(data, dict) and data.get("error"):
            err = data["error"]
            msg = err.get("error_user_msg") or err.get("message") or "noma'lum xato"
            raise MetaError(f"Meta: {msg}"[:400])
        return data

    def get(self, path: str, **params):
        params = {k: v for k, v in params.items() if v is not None}
        params["access_token"] = self.token
        return self._result(self._http.get(self._url(path), params=params, timeout=60))

    def post(self, path: str, **params):
        data = {k: (json.dumps(v) if isinstance(v, (dict, list)) else v) for k, v in params.items() if v is not None}
        data["access_token"] = self.token
        return self._result(self._http.post(self._url(path), data=data, timeout=60))


# --- ulash ---

def long_lived(token: str, session=None) -> str:
    """META_APP_ID va META_APP_SECRET berilgan bo'lsa, qisqa tokenni ~60 kunlik tokenga almashtiradi."""
    app_id, secret = os.environ.get("META_APP_ID", "").strip(), os.environ.get("META_APP_SECRET", "").strip()
    if not (app_id and secret):
        return token
    try:
        data = Meta(token, session).get("oauth/access_token", grant_type="fb_exchange_token", client_id=app_id,
                                        client_secret=secret, fb_exchange_token=token)
    except MetaError:
        return token  # allaqachon uzoq muddatli yoki tizim foydalanuvchisi tokeni
    return data.get("access_token") or token


def discover(meta: Meta) -> dict:
    """Token orqali Instagram akkaunti, Facebook sahifasi va reklama hisobini topadi."""
    pages = meta.get("me/accounts", fields="id,name,instagram_business_account{id,username}", limit=50)
    page = next((p for p in pages.get("data", []) if p.get("instagram_business_account")), None)
    if not page:
        raise MetaError("Tokenga ulangan Instagram Business/Creator akkaunti topilmadi. Instagram akkauntingiz "
                        "Facebook sahifaga ulanganini va tokenda kerakli ruxsatlar borligini tekshiring.")
    ig = page["instagram_business_account"]
    info = {"ig_user_id": str(ig["id"]), "username": ig.get("username", ""), "page_id": str(page["id"]),
            "page_name": page.get("name", ""), "ad_account_id": "", "currency": ""}
    try:
        accs = meta.get("me/adaccounts", fields="id,name,currency,account_status", limit=50).get("data", [])
    except MetaError:
        accs = []  # ads_management ruxsati yo'q: tahlil ishlaydi, target ishlamaydi
    acc = next((a for a in accs if a.get("account_status") == 1), None)
    if acc:
        info["ad_account_id"] = str(acc["id"])
        info["currency"] = acc.get("currency", "USD")
    return info


# --- tahlil ---

def fetch(meta: Meta, ig_user_id: str, limit: int = 30) -> dict:
    """Profil, oxirgi postlar (har biri insights bilan, imkon qadar) va 28 kunlik akkaunt ko'rsatkichlari."""
    profile = meta.get(ig_user_id, fields="username,name,biography,followers_count,follows_count,media_count")
    media = meta.get(f"{ig_user_id}/media", fields=MEDIA_FIELDS, limit=limit).get("data", [])
    for m in media:
        try:
            rows = meta.get(f"{m['id']}/insights", metric=MEDIA_METRICS).get("data", [])
            m["insights"] = {r["name"]: _value(r) for r in rows}
        except MetaError:
            m["insights"] = {}  # eski post yoki metrika bu turga mos emas
    account = {}
    until = datetime.now(timezone.utc)
    try:
        rows = meta.get(f"{ig_user_id}/insights", metric=ACCOUNT_METRICS, period="day", metric_type="total_value",
                        since=int((until - timedelta(days=28)).timestamp()), until=int(until.timestamp())).get("data", [])
        account = {r["name"]: _value(r) for r in rows}
    except MetaError:
        pass
    return {"profile": profile, "media": media, "account": account}


def _value(row: dict) -> int:
    if "total_value" in row:
        return int((row["total_value"] or {}).get("value") or 0)
    vals = row.get("values") or []
    return int(sum(int(v.get("value") or 0) for v in vals if isinstance(v.get("value"), (int, float))))


def _when(ts: str) -> datetime | None:
    try:
        return datetime.strptime(ts, "%Y-%m-%dT%H:%M:%S%z").astimezone(config.TZ)
    except (TypeError, ValueError):
        return None


def kind_of(m: dict) -> str:
    if m.get("media_product_type") == "REELS":
        return "Reels"
    return {"CAROUSEL_ALBUM": "Karusel", "VIDEO": "Video", "IMAGE": "Rasm"}.get(m.get("media_type"), "Boshqa")


def engagement(m: dict) -> int:
    ins = m.get("insights") or {}
    base = int(m.get("like_count") or 0) + int(m.get("comments_count") or 0)
    return base + int(ins.get("saved") or 0) + int(ins.get("shares") or 0)


def stats(data: dict) -> dict:
    """Xom ma'lumotdan tahlil: ER, post turlari, eng yaxshi vaqt, top postlar, chastota, hashteglar."""
    profile, media = data.get("profile") or {}, data.get("media") or []
    followers = int(profile.get("followers_count") or 0)
    n = len(media)
    eng = [engagement(m) for m in media]
    avg = sum(eng) / n if n else 0
    reach = [int((m.get("insights") or {}).get("reach") or 0) for m in media]
    by_kind: dict[str, list[int]] = {}
    for m, e in zip(media, eng):
        by_kind.setdefault(kind_of(m), []).append(e)
    hours, days = Counter(), Counter()
    hour_eng: dict[int, list[int]] = {}
    for m, e in zip(media, eng):
        w = _when(m.get("timestamp"))
        if w:
            hours[w.hour] += 1
            days[w.date()] += 1
            hour_eng.setdefault(w.hour, []).append(e)
    dates = sorted(days)
    span_days = max((dates[-1] - dates[0]).days, 1) if len(dates) > 1 else 7
    tags = Counter(t.lower() for m in media for t in re.findall(r"#(\w+)", m.get("caption") or ""))
    best_hours = sorted(hour_eng, key=lambda h: -sum(hour_eng[h]) / len(hour_eng[h]))[:3]
    top = sorted(zip(media, eng), key=lambda x: -x[1])[:3]
    weak = sorted(zip(media, eng), key=lambda x: x[1])[:2] if n > 4 else []
    return {
        "username": profile.get("username", ""),
        "followers": followers, "follows": int(profile.get("follows_count") or 0),
        "media_count": int(profile.get("media_count") or 0), "bio": (profile.get("biography") or "")[:300],
        "analyzed": n,
        "avg_engagement": round(avg, 1),
        "er": round(avg / followers * 100, 2) if followers else 0.0,
        "avg_reach": round(sum(reach) / n) if n and any(reach) else None,
        "per_week": round(n / span_days * 7, 1) if n else 0,
        "kinds": {k: {"count": len(v), "avg": round(sum(v) / len(v), 1)} for k, v in by_kind.items()},
        "best_hours": [f"{h:02d}:00" for h in best_hours],
        "top": [_short(m, e) for m, e in top],
        "weak": [_short(m, e) for m, e in weak],
        "hashtags": [t for t, _ in tags.most_common(10)],
        "account_28d": data.get("account") or {},
    }


def _short(m: dict, e: int) -> dict:
    ins = m.get("insights") or {}
    return {"id": m.get("id"), "type": kind_of(m), "caption": " ".join((m.get("caption") or "").split())[:150],
            "likes": int(m.get("like_count") or 0), "comments": int(m.get("comments_count") or 0),
            "saved": int(ins.get("saved") or 0), "reach": int(ins.get("reach") or 0), "engagement": e,
            "link": m.get("permalink", "")}


def er_grade(er: float) -> str:
    if er >= 6:
        return "a'lo"
    if er >= 3:
        return "yaxshi"
    if er >= 1:
        return "o'rtacha"
    return "past"


# --- target (reklama) ---

def minor_units(amount: float, currency: str) -> int:
    return int(round(amount * (1 if currency.upper() in ZERO_DECIMAL else 100)))


def boostable(meta: Meta, media_id: str) -> tuple[bool, str]:
    """Post reklama qilinishi mumkinmi (mualliflik musiqasi, filtr va h.k. bo'lsa yo'q)."""
    try:
        info = meta.get(media_id, fields="boost_eligibility_info").get("boost_eligibility_info") or {}
    except MetaError:
        return True, ""  # maydon mavjud bo'lmasa, Meta yaratishda o'zi aytadi
    if info.get("eligible_to_boost") is False:
        return False, str(info.get("boost_ineligible_reason") or "Meta bu postni reklama qilishga ruxsat bermaydi")
    return True, ""


def launch(meta: Meta, ig: dict, media_id: str, *, daily: float, days: int, audience: dict, goal: str = "faollik",
           name: str = "", start: datetime | None = None) -> dict:
    """Postni target qilish: kampaniya → ad set → creative → ad (PAUSED), keyin hammasi ACTIVE.
    audience: {"age_min", "age_max", "genders": [] | [1] | [2]}. Qaytaradi: yaratilgan obyektlar ID'lari."""
    if not ig.get("ad_account_id"):
        raise MetaError("Reklama hisobi topilmadi (ads_management ruxsati bilan tokenni qayta ulang)")
    if not 1 <= daily <= MAX_DAILY or not 1 <= days <= MAX_DAYS:
        raise MetaError(f"Byudjet 1–{MAX_DAILY}, muddat 1–{MAX_DAYS} kun bo'lishi kerak")
    if goal not in GOALS:
        goal = "faollik"
    _, objective, optimization, destination = GOALS[goal]
    act = ig["ad_account_id"] if ig["ad_account_id"].startswith("act_") else "act_" + ig["ad_account_id"]
    start = start or datetime.now(timezone.utc) + timedelta(minutes=10)
    end = start + timedelta(days=days)
    name = name or f"SMM agent · {media_id} · {start.astimezone(config.TZ):%d.%m}"
    camp = meta.post(f"{act}/campaigns", name=name, objective=objective, status="PAUSED",
                     special_ad_categories=[], buying_type="AUCTION", is_adset_budget_sharing_enabled="false")["id"]
    created = {"campaign_id": camp}
    try:
        targeting = {"geo_locations": {"countries": audience.get("countries") or ["UZ"]},
                     "age_min": int(audience.get("age_min") or 18), "age_max": int(audience.get("age_max") or 45),
                     "publisher_platforms": ["instagram"],
                     "instagram_positions": ["stream", "story", "explore", "reels"]}
        if audience.get("genders"):
            targeting["genders"] = audience["genders"]
        adset = meta.post(f"{act}/adsets", name=name, campaign_id=camp, status="PAUSED",
                          daily_budget=minor_units(daily, ig.get("currency") or "USD"),
                          billing_event="IMPRESSIONS", optimization_goal=optimization,
                          bid_strategy="LOWEST_COST_WITHOUT_CAP", destination_type=destination,
                          targeting=targeting, start_time=start.isoformat(), end_time=end.isoformat())["id"]
        created["adset_id"] = adset
        creative = meta.post(f"{act}/adcreatives", name=name, object_id=ig["page_id"],
                             instagram_user_id=ig["ig_user_id"], source_instagram_media_id=media_id)["id"]
        created["creative_id"] = creative
        ad = meta.post(f"{act}/ads", name=name, adset_id=adset, creative={"creative_id": creative},
                       status="PAUSED")["id"]
        created["ad_id"] = ad
        for oid in (ad, adset, camp):
            meta.post(oid, status="ACTIVE")
    except MetaError:
        try:
            meta.post(camp, status="DELETED")  # chala kampaniya qolmasin
        except MetaError:
            pass
        raise
    created.update({"media_id": media_id, "daily": daily, "days": days, "currency": ig.get("currency") or "USD",
                    "goal": goal, "end": end.isoformat()})
    return created


def set_status(meta: Meta, campaign_id: str, status: str) -> None:
    meta.post(campaign_id, status=status)


def results(meta: Meta, campaign_id: str) -> dict:
    """Kampaniya natijasi: sarflangan pul, qamrov, ko'rishlar, kliklar va holati."""
    info = meta.get(campaign_id, fields="status,effective_status")
    try:
        rows = meta.get(f"{campaign_id}/insights", fields="spend,reach,impressions,clicks,actions",
                        date_preset="maximum").get("data", [])
    except MetaError:
        rows = []
    row = rows[0] if rows else {}
    actions = {a.get("action_type"): int(float(a.get("value") or 0)) for a in row.get("actions") or []}
    return {"status": info.get("effective_status") or info.get("status", ""),
            "spend": float(row.get("spend") or 0), "reach": int(row.get("reach") or 0),
            "impressions": int(row.get("impressions") or 0), "clicks": int(row.get("clicks") or 0),
            "engagement": actions.get("post_engagement", 0)}
