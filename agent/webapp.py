"""Telegram Mini App: har bir kanal egasi uchun boshqaruv paneli (jadval, brend, izohlar, statistika).

Har bir so'rovda Telegram imzolagan initData tekshiriladi; foydalanuvchi faqat o'z kanalini ko'radi.
"""
from datetime import timedelta
import hashlib
import hmac
import json
import re
import time
from pathlib import Path
from urllib.parse import parse_qsl

from . import billing, brand as brandmod, config, images, instagram as igmod, schedule
from .db import DB, Order, Plan, Tenant, aware, local_day, now

STATIC = Path(__file__).resolve().parent / "static"
MAX_AGE = 24 * 3600  # initData shu muddatdan eski bo'lsa, qabul qilinmaydi


def verify_init_data(init_data: str, token: str, now=time.time) -> dict | None:
    """Telegram imzosini tekshiradi va foydalanuvchini qaytaradi (yoki None)."""
    try:
        pairs = dict(parse_qsl(init_data or "", keep_blank_values=True, strict_parsing=True))
    except ValueError:
        return None
    received = pairs.pop("hash", "")
    if not received:
        return None
    check = "\n".join(f"{k}={v}" for k, v in sorted(pairs.items()))
    secret = hmac.new(b"WebAppData", token.encode(), hashlib.sha256).digest()
    expected = hmac.new(secret, check.encode(), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected, received):
        return None
    try:
        if now() - int(pairs.get("auth_date", "0")) > MAX_AGE:
            return None
        user = json.loads(pairs.get("user", "{}"))
    except ValueError:
        return None
    return user if isinstance(user, dict) and user.get("id") else None


def _plan_view(p: Plan) -> dict:
    return {"code": p.code, "name": p.name, "price": p.price, "posts_per_day": p.posts_per_day,
            "replies_per_day": p.replies_per_day}


def _order_view(o: Order) -> dict:
    return {"ref": o.ref, "plan": o.plan_code, "months": o.months, "amount": o.amount, "status": o.status,
            "method": o.method, "date": local_day(aware(o.performed_at or o.created_at))}


class Panel:
    def __init__(self, bot, db: DB, jobs):
        self.bot = bot
        self.db = db
        self.jobs = jobs  # og'ir ishlar (post yozish) shu oqimda bajariladi

    def summary(self, t: Tenant | None, user_id: int | None = None) -> dict:
        is_admin = user_id is not None and user_id == self.bot.admin
        if not t:
            return {"onboarding": True, "is_admin": is_admin,
                    "channel_link": self.bot.channel_link() if self.bot.username else ""}
        cfg = billing.effective(self.db, t)
        db_error = None
        try:
            replies, counts = self.db.replies(t.id, 50), self.db.replies_today(t.id)
        except Exception as e:
            replies, counts = [], {"total": 0, "replied": 0, "silent": 0, "escalated": 0, "error": 0}
            db_error = "Bazaga ulanib bo'lmadi: " + (str(e).splitlines()[0][:150] if str(e) else type(e).__name__)
        # jadval faqat post chiqa oladigan kanalda: anketasiz (setup) yoki muddati tugaganda postlar chiqmaydi
        on = cfg["auto_posts"] and cfg["schedule"] and t.status in ("trial", "active", "owner")
        posts = self.db.posts(t.id, 30)
        today = local_day()
        return {
            "tenant": {"id": t.id, "title": t.channel_title, "ref": t.channel_ref, "status": t.status,
                       "until": None if t.is_owner else (schedule.fmt_date(t.active_until) if t.active_until else None),
                       "group": bool(t.group_id)},
            "brand": t.brand or {},
            "settings": cfg,
            "today": {
                "posts": self.db.posts_today(t.id),
                "posts_planned": len(cfg["schedule"]) if on else 0,
                "next_post": schedule.next_post_time(cfg["schedule"]) if on else None,
                "replies": counts,
                "timeline": self._timeline(t, cfg) if on else [],
            },
            "posts": [{"date": p.day, "kind": p.kind, "auto": p.auto, "preview": p.preview,
                       "link": t.link(p.mids[0]) if p.mids else ""} for p in posts],
            "replies": replies,
            "waiting": [r for r in replies if r.get("status") == "escalated" and r.get("day") == today],
            "db": {"persistent": True, "error": db_error},
            "channel": f"https://t.me/{t.channel_username}" if t.channel_username else "",
            "group_link": self.bot.group_link() if self.bot.username else "",
            "is_admin": is_admin,
            "billing": self.billing_info(t),
            "themes": [{"code": c, "name": n} for c, n in config.CARD_THEMES.items()],
            "default_theme": images.default_theme(),
        }

    def _timeline(self, t: Tenant, cfg: dict) -> list[dict]:
        try:
            rows = self.db.slot_posts(t.id, local_day())
        except Exception:
            rows = []
        posts = {p.slot: {"status": p.status, "preview": p.preview,
                          "link": t.link(p.mids[0]) if p.mids else ""} for p in rows}
        return schedule.day_timeline(cfg["schedule"], posts)

    def billing_info(self, t: Tenant) -> dict:
        lim = billing.limits(self.db, t)
        return {
            "plan": lim, "status": t.status, "owner": t.is_owner,
            "until": None if t.is_owner else (schedule.fmt_date(t.active_until) if t.active_until else None),
            "plans": [_plan_view(p) for p in self.db.plans(only_active=True)],
            "months": list(billing.MONTH_OPTIONS),
            "payme_ready": bool(billing.payme_settings(self.db)["merchant_id"]),
            "orders": [_order_view(o) for o in self.db.orders(t.id, 5)],
        }

    def update_settings(self, t: Tenant, body: dict) -> dict:
        changes = schedule.clean(body or {})
        lim = billing.limits(self.db, t)
        if len(changes.get("schedule", [])) > lim["posts_per_day"]:
            raise ValueError(f"«{lim['name']}» tarifida kuniga {lim['posts_per_day']} tagacha post. "
                             "Ko'proq kerak bo'lsa, tarifni o'zgartiring (Obuna bo'limi).")
        t = self.db.merge_json(t.id, "settings", changes)
        return {"settings": billing.effective(self.db, t)}

    def order(self, t: Tenant, body: dict) -> dict:
        body = body or {}
        plan = self.db.plan(str(body.get("plan") or ""))
        months = body.get("months")
        if t.is_owner:
            raise ValueError("Bu sizning kanalingiz: obuna kerak emas")
        if not plan or not plan.active:
            raise ValueError("Tarif topilmadi")
        if months not in billing.MONTH_OPTIONS:
            raise ValueError("Muddat noto'g'ri")
        if not brandmod.is_complete(t.brand):
            raise ValueError("Avval brend anketasini to'ldiring")
        amount = billing.price(plan.price, months)
        o = self.db.create_order(t.id, plan.code, months, amount)
        back = f"https://t.me/{self.bot.username}" if self.bot.username else ""
        return {"order": o.ref, "amount": amount, "url": billing.checkout_url(self.db, o, back)}

    # --- platforma egasi (admin) ---
    def admin_summary(self) -> dict:
        month_start = now().astimezone(config.TZ).replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        costs = self.db.cost_by_tenant(local_day(month_start))
        tenants = self.db.tenants()
        plans = {p.code: p.name for p in self.db.plans()}
        orders = self.db.orders(limit=50)
        titles = {t.id: t.channel_title for t in tenants}
        return {
            "stats": {
                "tenants": sum(1 for t in tenants if not t.removed),
                "paid": sum(1 for t in tenants if t.status == "active" and t.plan_code),
                "trial": sum(1 for t in tenants if t.status == "trial"),
                "own": sum(1 for t in tenants if t.status == "owner"),
                "expired": sum(1 for t in tenants if t.status == "expired"),
                "revenue_month": self.db.revenue_since(month_start),
                "cost_month": round(sum(costs.values()), 2),
            },
            "tenants": [{"id": t.id, "title": t.channel_title, "ref": t.channel_ref, "owner": t.owner_name,
                         "owner_id": t.owner_id, "status": t.status, "plan": plans.get(t.plan_code, ""),
                         "until": None if t.is_owner else (schedule.fmt_date(t.active_until) if t.active_until else None),
                         "posts_today": self.db.posts_today(t.id), "cost_month": round(costs.get(t.id, 0.0), 2),
                         # qo'lda berilgan muddat: to'lovsiz paid_until (eski +30/+7 tugmalaridan qolgan)
                         "manual": bool(t.paid_until) and not self.db.has_paid_orders(t.id),
                         "link": f"https://t.me/{t.channel_username}" if t.channel_username else ""}
                        for t in reversed(tenants)],
            "plans": [{**_plan_view(p), "active": p.active} for p in self.db.plans()],
            "orders": [{**_order_view(o), "tenant": titles.get(o.tenant_id, f"#{o.tenant_id}")} for o in orders],
            "payme": billing.public_payme_settings(self.db),
            "webhook": f"{self.bot.public_url}/payme" if self.bot.public_url else "",
        }

    def admin_plan(self, body: dict) -> dict:
        body = body or {}
        fields = {}
        if isinstance(body.get("name"), str) and body["name"].strip():
            fields["name"] = body["name"].strip()[:60]
        for key, lo, hi in (("price", 0, 100_000_000), ("posts_per_day", 1, schedule.MAX_SLOTS),
                            ("replies_per_day", 0, 5000)):
            if key in body:
                try:
                    fields[key] = max(lo, min(hi, int(body[key])))
                except (TypeError, ValueError):
                    raise ValueError(f"{key}: son bo'lishi kerak")
        if isinstance(body.get("active"), bool):
            fields["active"] = body["active"]
        p = self.db.update_plan(str(body.get("code") or ""), **fields)
        if not p:
            raise ValueError("Tarif topilmadi")
        return {"plan": {**_plan_view(p), "active": p.active}}

    def admin_extend(self, body: dict) -> dict:
        body = body or {}
        try:
            tid, days = int(body.get("tenant_id")), int(body.get("days"))
        except (TypeError, ValueError):
            raise ValueError("tenant_id va days son bo'lishi kerak")
        if not -3650 <= days <= 3650:
            raise ValueError("Kunlar soni noto'g'ri")
        t = self.db.extend(tid, days)
        if not t:
            raise ValueError("Mijoz topilmadi")
        plan = body.get("plan")
        if plan is not None:
            if plan and not self.db.plan(plan):
                raise ValueError("Tarif topilmadi")
            t = self.db.update_tenant(t.id, plan_code=plan or None)
        if days > 0:
            self.bot.notify(t.owner_id, f"✅ Obunangiz uzaytirildi: {schedule.fmt_date(t.active_until)}gacha. Rahmat!")
        return {"until": schedule.fmt_date(t.active_until), "status": t.status}

    def admin_reset(self, body: dict) -> dict:
        """Qo'lda berilgan muddatni bekor qiladi: kanal oddiy sinov tartibiga qaytadi.
        To'lov qilingan kanalda ishlamaydi (sotib olingan muddat o'chmasligi uchun)."""
        try:
            tid = int((body or {}).get("tenant_id"))
        except (TypeError, ValueError):
            raise ValueError("tenant_id son bo'lishi kerak")
        t = self.db.get_tenant(tid)
        if not t:
            raise ValueError("Mijoz topilmadi")
        if self.db.has_paid_orders(t.id):
            raise ValueError("Bu kanal uchun to'lov qilingan: muddatni bekor qilib bo'lmaydi")
        fields = {"paid_until": None, "plan_code": None}
        if brandmod.is_complete(t.brand) and t.trial_until is None:  # anketa bor, sinov hali boshlanmagan
            fields["trial_until"] = now() + timedelta(days=billing.TRIAL_DAYS)
        t = self.db.update_tenant(t.id, **fields)
        return {"status": t.status, "until": schedule.fmt_date(t.active_until) if t.active_until else None}

    def admin_payme(self, body: dict) -> dict:
        return {"payme": billing.save_payme_settings(self.db, body or {})}

    def save_brand(self, t: Tenant, body: dict) -> dict:
        data = brandmod.clean(body or {})
        if t.brand.get("raw") and not data.get("raw"):
            data["raw"] = t.brand["raw"]  # eski matnli brend saqlanib qoladi
        if not brandmod.is_complete(data):
            raise ValueError("Kamida fan va auditoriyani kiriting")
        first = t.status == "setup"
        t = self.db.save_brand(t.id, data)
        if first and t.is_owner:
            self.bot.notify(t.owner_id, "🎉 Tayyor! Bu sizning kanalingiz: obunasiz va muddatsiz ishlaydi. "
                                        "Postlar jadval bo'yicha chiqadi: jadvalni panel → Jadval bo'limida o'zgartirasiz.")
        elif first:
            self.bot.notify(t.owner_id, f"🎉 Tayyor! Bepul sinov {schedule.fmt_date(t.active_until)}gacha. "
                                        "Postlar jadval bo'yicha chiqadi: jadvalni panel → Jadval bo'limida o'zgartirasiz.")
        return {"brand": t.brand, "status": t.status,
                "until": None if t.is_owner else schedule.fmt_date(t.active_until)}

    def remove_channel(self, t: Tenant, body: dict) -> dict:
        """Kanalni uzish: postlar va izohlarga javob to'xtaydi, bot kanal va guruhdan chiqadi.
        Obuna muddati va brend saqlanadi: bot qayta admin qilinsa, kanal shu holatida davom etadi."""
        if (body or {}).get("confirm") is not True:
            raise ValueError("Tasdiqlash kerak")
        self.db.update_tenant(t.id, removed=True)
        self.bot.leave(t.channel_id)
        self.bot.leave(t.group_id)
        tail = ("brend va jadval saqlangan." if t.is_owner else "obuna muddati saqlangan.")
        self.bot.notify(t.owner_id, f"🔌 «{t.channel_title}» kanali uzildi: postlar va izohlarga javob to'xtadi. "
                                    f"Qayta ulash uchun botni kanalga yana admin qiling: {tail}")
        return {"removed": t.id}

    def post_now(self, t: Tenant, body: dict) -> dict:
        kind = (body or {}).get("kind")
        if kind not in schedule.KINDS:
            raise ValueError("kind: post yoki test bo'lishi kerak")
        self._require_active(t)
        self.jobs.submit(self._run, t, self.bot.auto_post, t, kind)
        return {"ok": True, "message": "Tayyorlanyapti: 1–2 daqiqada kanalga chiqadi"}

    def draft(self, t: Tenant, body: dict) -> dict:
        self._require_active(t)
        topic = " ".join(str((body or {}).get("topic") or "").split())[:300] or None
        self.jobs.submit(self._run, t, self.bot.send_draft, t, topic)
        return {"ok": True, "message": "Qoralama bir necha soniyada chatga keladi"}

    # --- Instagram (tahlil va target) ---
    def ig_status(self, t: Tenant, body=None) -> dict:
        return self.bot.ig_public(self.bot._ig(t))

    def ig_connect(self, t: Tenant, body: dict) -> dict:
        token = (body or {}).get("token")
        if not isinstance(token, str) or not token.strip() or len(token) > 2000:
            raise ValueError("Tokenni kiriting")
        self.bot.ig_connect(t.owner_id, token)
        return self.ig_status(t)

    def ig_disconnect(self, t: Tenant, body=None) -> dict:
        self.bot.ig_disconnect(t.owner_id)
        return self.ig_status(t)

    def ig_analysis(self, t: Tenant, body=None) -> dict:
        self._require_active(t)
        st = self.bot.ig_stats(t)
        return {"stats": st, "advice": self.bot.ig_advice(t, st) if st["analyzed"] else "",
                "grade": igmod.er_grade(st["er"]),
                "account_names": igmod.METRIC_NAMES}

    def ig_media(self, t: Tenant, body=None) -> dict:
        return {"media": self.bot.ig_media(t, limit=12)}

    def ig_audience(self, t: Tenant, body: dict) -> dict:
        self._require_active(t)
        media_id = str((body or {}).get("media_id") or "")
        if not re.fullmatch(r"\w{1,40}", media_id):
            raise ValueError("Post tanlanmagan")
        return self.bot.ig_audience(t, media_id)

    def ig_launch(self, t: Tenant, body: dict) -> dict:
        body = body or {}
        if body.get("confirm") is not True:
            raise ValueError("Tasdiqlash kerak")
        try:
            daily, days = float(body.get("daily")), int(body.get("days"))
            audience = {"age_min": int(body.get("age_min")), "age_max": int(body.get("age_max")),
                        "gender": body.get("gender") if body.get("gender") in ("male", "female") else "all"}
        except (TypeError, ValueError):
            raise ValueError("Byudjet yoki auditoriya noto'g'ri")
        nonce = str(body.get("nonce") or "")[:40]
        if not nonce:
            raise ValueError("Tasdiqlash kerak")
        res = self.bot.ig_launch(t, str(body.get("media_id") or ""), daily, days, str(body.get("goal") or ""),
                                 audience, key=f"panel:{nonce}")
        return {"campaign_id": res["campaign_id"], "end": res["end"][:10]}

    def ig_campaigns(self, t: Tenant, body=None) -> dict:
        return {"campaigns": self.bot.ig_campaigns(t)}

    def ig_campaign(self, t: Tenant, body: dict) -> dict:
        body = body or {}
        self.bot.ig_set_status(t, str(body.get("id") or ""), active=body.get("active") is True)
        return {"campaigns": self.bot.ig_campaigns(t)}

    @staticmethod
    def _require_active(t: Tenant) -> None:
        if not t.is_active():
            raise ValueError("Obuna faol emas" if t.brand else "Avval brend anketasini to'ldiring")

    def _run(self, t: Tenant, fn, *args):
        try:
            fn(*args)
        except Exception as e:
            self.bot.notify(t.owner_id, f"⚠️ Paneldan buyruq bajarilmadi: {str(e)[:300]}")

    def pick_tenant(self, user_id: int, channel) -> tuple[Tenant | None, list[Tenant]]:
        """Panelda tanlangan kanal: X-Channel (tenant id) egasiga tegishli bo'lsa o'sha, aks holda oxirgi ulangani."""
        mine = self.db.tenants_by_owner(user_id)
        try:
            want = int(channel) if channel not in (None, "") else None
        except (TypeError, ValueError):
            want = None
        chosen = next((t for t in mine if t.id == want), None)
        return (chosen or (mine[0] if mine else None)), mine

    def handle(self, user_id: int, method: str, path: str, body: dict | None, channel=None) -> tuple[int, dict]:
        if path.startswith("/api/admin/"):
            if user_id != self.bot.admin:
                return 403, {"error": "Faqat platforma egasi uchun"}
            admin = {("GET", "/api/admin/summary"): lambda: self.admin_summary(),
                     ("POST", "/api/admin/plan"): lambda: self.admin_plan(body),
                     ("POST", "/api/admin/extend"): lambda: self.admin_extend(body),
                     ("POST", "/api/admin/reset"): lambda: self.admin_reset(body),
                     ("POST", "/api/admin/payme"): lambda: self.admin_payme(body)}.get((method, path))
            if not admin:
                return 404, {"error": "topilmadi"}
            try:
                return 200, admin()
            except ValueError as e:
                return 400, {"error": str(e)}
        t, mine = self.pick_tenant(user_id, channel)
        if (method, path) == ("GET", "/api/summary"):
            data = self.summary(t, user_id)
            data["channels"] = [{"id": x.id, "title": x.channel_title or x.channel_ref, "ref": x.channel_ref,
                                 "status": x.status} for x in mine]
            data["add_channel_link"] = self.bot.channel_link() if self.bot.username else ""
            return 200, data
        routes = {("POST", "/api/settings"): self.update_settings, ("POST", "/api/brand"): self.save_brand,
                  ("POST", "/api/post"): self.post_now, ("POST", "/api/draft"): self.draft,
                  ("POST", "/api/order"): self.order, ("POST", "/api/channel/remove"): self.remove_channel,
                  ("GET", "/api/instagram"): self.ig_status, ("POST", "/api/instagram/connect"): self.ig_connect,
                  ("POST", "/api/instagram/disconnect"): self.ig_disconnect,
                  ("POST", "/api/instagram/analysis"): self.ig_analysis, ("GET", "/api/instagram/media"): self.ig_media,
                  ("POST", "/api/instagram/audience"): self.ig_audience,
                  ("POST", "/api/instagram/launch"): self.ig_launch,
                  ("GET", "/api/instagram/campaigns"): self.ig_campaigns,
                  ("POST", "/api/instagram/campaign"): self.ig_campaign}
        fn = routes.get((method, path))
        if not fn:
            return 404, {"error": "topilmadi"}
        if not t:
            return 400, {"error": "Avval botni kanalingizga qo'shing"}
        try:
            return 200, fn(t, body)
        except (ValueError, igmod.MetaError) as e:
            return 400, {"error": str(e)}
        except OSError:
            return 502, {"error": "Meta (Instagram) bilan aloqa bo'lmadi, birozdan keyin urinib ko'ring"}
