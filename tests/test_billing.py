"""Obuna: tarif cheklovlari, Payme Merchant API, admin bo'limi."""
import base64
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta

import pytest
from sqlalchemy import create_engine, text

from agent import billing, db as dbmod, webapp
from conftest import ADMIN, OWNER, make_tenant

KEY = "kassa-kaliti"


class FakeBot:
    admin, username, public_url = ADMIN, "smmaiagent", "https://srv.example"

    def __init__(self):
        self.notes = []

    def notify(self, chat_id, text, **kw):
        self.notes.append((chat_id, text))

    def channel_link(self):
        return ""

    def group_link(self):
        return ""


def auth(key=KEY):
    return "Basic " + base64.b64encode(f"Paycom:{key}".encode()).decode()


def rpc(p, method, params, key=KEY, rid=1):
    return p.handle({"id": rid, "method": method, "params": params}, auth(key))


@pytest.fixture
def setup(db):
    billing.save_payme_settings(db, {"merchant_id": "m123", "key": KEY, "mxik": "10305013001000000",
                                     "package_code": "1545643", "vat": 12})
    t = make_tenant(db)
    notes = []
    return db, t, billing.Payme(db, notify=lambda c, x: notes.append((c, x))), notes


# --- cheklovlar ---

def test_trial_plan_and_owner_limits(db):
    t = make_tenant(db, settings={"reply_limit": 500, "schedule": [{"time": f"{h:02d}:00", "kind": "post"}
                                                                   for h in range(8, 14)]})
    cfg = billing.effective(db, t)
    assert cfg["limits"]["code"] == "trial" and len(cfg["schedule"]) == 2 and cfg["reply_limit"] == 50
    t = db.update_tenant(t.id, plan_code="start", paid_until=dbmod.now() + timedelta(days=30))
    cfg = billing.effective(db, t)
    assert cfg["limits"]["name"] == "Boshlang'ich" and [s["time"] for s in cfg["schedule"]] == ["08:00", "09:00"]
    t = db.update_tenant(t.id, plan_code=None)
    assert billing.limits(db, t)["code"] == "owner"  # tarifsiz to'langan: cheksiz (platforma egasi kanali)


def test_default_plans_are_seeded_once(db):
    assert [p.code for p in db.plans()] == ["start", "standard", "pro"]
    db.update_plan("start", price=59_000)
    db._seed_plans()  # qayta ishga tushganda admin o'zgartirgan narx ustidan yozilmaydi
    assert db.plan("start").price == 59_000


def test_new_column_is_added_to_existing_table(tmp_path):
    url = f"sqlite:///{tmp_path / 'old.db'}"
    eng = create_engine(url)
    with eng.begin() as c:  # 1-bosqichdagi jadval: plan_code ustuni yo'q
        c.execute(text("create table tenants (id integer primary key, owner_id bigint, owner_name varchar(200), "
                       "channel_id bigint unique, channel_username varchar(100), channel_title varchar(300), "
                       "group_id bigint, brand json, settings json, meta json, trial_until datetime, "
                       "paid_until datetime, removed boolean, created_at datetime)"))
    d = dbmod.DB(url)
    t, _ = d.link_channel(-1, 5, "", "k", "K")
    assert d.update_tenant(t.id, plan_code="pro").plan_code == "pro"


# --- Payme ---

def test_checkout_url(setup):
    db, t, p, _ = setup
    o = db.create_order(t.id, "standard", 1, 99_000)
    url = billing.checkout_url(db, o, "https://t.me/smmaiagent")
    decoded = base64.b64decode(url.rsplit("/", 1)[1]).decode()
    assert url.startswith("https://checkout.paycom.uz/")
    assert decoded == f"m=m123;ac.order_id={o.ref};a=9900000;l=uz;c=https://t.me/smmaiagent"


def test_full_payment_extends_subscription_and_sets_plan(setup):
    db, t, p, notes = setup
    trial_until = t.active_until
    o = db.create_order(t.id, "pro", 3, 537_000)
    acc = {"order_id": o.ref}
    check = rpc(p, "CheckPerformTransaction", {"amount": 53_700_000, "account": acc})
    assert check["result"]["allow"] and check["result"]["detail"]["items"][0]["code"] == "10305013001000000"
    assert rpc(p, "CheckPerformTransaction", {"amount": 100, "account": acc})["error"]["code"] == -31001
    assert rpc(p, "CheckPerformTransaction", {"amount": 1, "account": {"order_id": "s999"}})["error"]["code"] == -31050

    created = rpc(p, "CreateTransaction", {"id": "tx1", "time": 1, "amount": 53_700_000, "account": acc})
    assert created["result"]["state"] == 1
    assert rpc(p, "CreateTransaction", {"id": "tx1", "amount": 53_700_000, "account": acc})["result"]["state"] == 1
    assert rpc(p, "CreateTransaction", {"id": "tx2", "amount": 53_700_000, "account": acc})["error"]["code"] == -31099

    done = rpc(p, "PerformTransaction", {"id": "tx1"})
    assert done["result"]["state"] == 2
    t2 = db.get_tenant(t.id)
    assert t2.plan_code == "pro" and t2.status == "active"
    assert t2.active_until - trial_until == timedelta(days=90)
    assert rpc(p, "PerformTransaction", {"id": "tx1"})["result"]["state"] == 2  # qayta: ikki marta uzaymaydi
    assert db.get_tenant(t.id).active_until == t2.active_until
    assert any(c == OWNER and "To'lov qabul qilindi" in x for c, x in notes)
    assert any(c == "admin" and "537 000" in x for c, x in notes)
    assert rpc(p, "CheckTransaction", {"id": "tx1"})["result"]["state"] == 2
    stmt = rpc(p, "GetStatement", {"from": 0, "to": 10 ** 15})["result"]["transactions"]
    assert stmt[0]["id"] == "tx1" and stmt[0]["account"] == acc

    cancel = rpc(p, "CancelTransaction", {"id": "tx1", "reason": 5})
    assert cancel["result"]["state"] == -2
    assert db.get_tenant(t.id).active_until == trial_until  # pul qaytarildi: kunlar olib qo'yildi
    assert db.revenue_since(dbmod.now() - timedelta(days=1)) == 0


def test_payme_auth_errors_and_timeouts(setup):
    db, t, p, _ = setup
    o = db.create_order(t.id, "start", 1, 49_000)
    assert rpc(p, "CheckPerformTransaction", {"amount": 4_900_000, "account": {"order_id": o.ref}},
               key="xato")["error"]["code"] == -32504
    assert p.handle({"id": 1, "method": "Yoq", "params": {}}, auth())["error"]["code"] == -32601
    assert p.handle("[]", auth())["error"]["code"] == -32600
    rpc(p, "CreateTransaction", {"id": "tx9", "amount": 4_900_000, "account": {"order_id": o.ref}})
    with db.session() as s:
        row = s.get(dbmod.Order, o.id)
        row.payme_created_at = dbmod.now() - timedelta(hours=13)
        s.commit()
    assert rpc(p, "PerformTransaction", {"id": "tx9"})["error"]["code"] == -31008
    assert db.get_order(o.id).status == "cancelled" and db.get_order(o.id).cancel_reason == 4


def test_payme_without_key_rejects_everyone(db):
    p = billing.Payme(db)
    assert p.handle({"id": 1, "method": "CheckTransaction", "params": {"id": "x"}}, auth(""))["error"]["code"] == -32504


def test_change_password(setup):
    db, t, p, _ = setup
    assert rpc(p, "ChangePassword", {"password": "yangi"})["result"]["success"]
    assert rpc(p, "CheckTransaction", {"id": "x"}, key="yangi")["error"]["code"] == -31003


# --- panel: obuna va admin ---

def test_owner_orders_plan_and_schedule_respects_limit(setup):
    db, t, _, _ = setup
    panel = webapp.Panel(FakeBot(), db, ThreadPoolExecutor(1))
    s = panel.handle(OWNER, "GET", "/api/summary", None)[1]
    assert s["billing"]["plan"]["code"] == "trial" and s["billing"]["payme_ready"] and len(s["billing"]["plans"]) == 3
    assert s["is_admin"] is False
    code, data = panel.handle(OWNER, "POST", "/api/order", {"plan": "standard", "months": 3})
    assert code == 200 and data["amount"] == 297_000 and data["url"].startswith("https://checkout.paycom.uz/")
    assert panel.handle(OWNER, "POST", "/api/order", {"plan": "standard", "months": 2})[0] == 400
    five = [{"time": f"{h:02d}:00", "kind": "post"} for h in range(8, 13)]
    code, err = panel.handle(OWNER, "POST", "/api/settings", {"schedule": five})
    assert code == 400 and "2 tagacha" in err["error"]


def test_admin_section(setup):
    db, t, p, _ = setup
    bot = FakeBot()
    panel = webapp.Panel(bot, db, ThreadPoolExecutor(1))
    assert panel.handle(OWNER, "GET", "/api/admin/summary", None)[0] == 403
    o = db.create_order(t.id, "start", 1, 49_000)
    rpc(p, "CreateTransaction", {"id": "a1", "amount": 4_900_000, "account": {"order_id": o.ref}})
    rpc(p, "PerformTransaction", {"id": "a1"})
    code, s = panel.handle(ADMIN, "GET", "/api/admin/summary", None)
    assert code == 200 and s["stats"]["revenue_month"] == 49_000 and s["stats"]["paid"] == 1
    assert s["tenants"][0]["plan"] == "Boshlang'ich" and s["orders"][0]["status"] == "paid"
    assert s["payme"]["key_set"] and "key" not in s["payme"] and s["webhook"] == "https://srv.example/payme"

    assert panel.handle(ADMIN, "POST", "/api/admin/plan", {"code": "start", "price": 59000, "active": False})[0] == 200
    assert db.plan("start").price == 59_000 and not db.plan("start").active
    assert panel.handle(ADMIN, "POST", "/api/admin/plan", {"code": "yoq"})[0] == 400
    before = db.get_tenant(t.id).active_until
    assert panel.handle(ADMIN, "POST", "/api/admin/extend", {"tenant_id": t.id, "days": 7, "plan": "pro"})[0] == 200
    t2 = db.get_tenant(t.id)
    assert t2.active_until - before == timedelta(days=7) and t2.plan_code == "pro"
    assert any(c == OWNER and "uzaytirildi" in x for c, x in bot.notes)
    panel.handle(ADMIN, "POST", "/api/admin/payme", {"merchant_id": "m999", "key": ""})
    assert billing.payme_settings(db)["merchant_id"] == "m999" and billing.payme_settings(db)["key"] == KEY


def test_admin_resets_manual_period_but_not_paid(setup):
    db, t, p, _ = setup
    panel = webapp.Panel(FakeBot(), db, ThreadPoolExecutor(1))
    blank = db.link_channel(-50, OWNER, title="MY BAZA")[0]
    db.extend(blank.id, 74)  # eski +30/+7 tugmalaridan qolgan muddat, anketa yo'q
    row = next(x for x in panel.handle(ADMIN, "GET", "/api/admin/summary", None)[1]["tenants"] if x["id"] == blank.id)
    assert row["manual"] is True
    assert panel.handle(OWNER, "POST", "/api/admin/reset", {"tenant_id": blank.id})[0] == 403
    code, d = panel.handle(ADMIN, "POST", "/api/admin/reset", {"tenant_id": blank.id})
    assert code == 200 and d["status"] == "setup" and d["until"] is None
    b = db.get_tenant(blank.id)
    assert b.paid_until is None and b.plan_code is None and billing.limits(db, b)["code"] == "trial"
    db.save_brand(b.id, {"subject": "Matematika", "audience": "Abituriyentlar"})
    b = db.get_tenant(b.id)  # anketa to'ldirilgach oddiy 3 kunlik sinov boshlanadi
    assert b.status == "trial" and billing.limits(db, b)["posts_per_day"] == 2
    # to'langan kanalning muddati o'chirilmaydi
    o = db.create_order(t.id, "start", 1, 49_000)
    rpc(p, "CreateTransaction", {"id": "r1", "amount": 4_900_000, "account": {"order_id": o.ref}})
    rpc(p, "PerformTransaction", {"id": "r1"})
    assert panel.handle(ADMIN, "POST", "/api/admin/reset", {"tenant_id": t.id})[0] == 400
    assert db.get_tenant(t.id).paid_until is not None
