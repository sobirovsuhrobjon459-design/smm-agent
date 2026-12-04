"""Obuna: tarif cheklovlari, Payme to'lov havolasi va Payme Merchant API (JSON-RPC).

Payme kabinetida smm-agent uchun alohida kassa ochiladi; uning manzili: <server>/payme.
Buyurtma Payme'ga account.order_id = "s<raqam>" ko'rinishida beriladi.
"""
import base64
import hmac
import logging
import os
import threading
from datetime import timedelta

from sqlalchemy import select

from . import schedule
from .db import DB, Order, Tenant, aware, now

log = logging.getLogger("smm-agent")

TRIAL_DAYS = 3
TRIAL = {"code": "trial", "name": "Bepul sinov", "posts_per_day": 2, "replies_per_day": 50}
UNLIMITED = {"code": "owner", "name": "Cheksiz", "posts_per_day": schedule.MAX_SLOTS, "replies_per_day": 1000}
DAYS_PER_MONTH = 30
MONTH_OPTIONS = (1, 3, 6)
TIMEOUT = timedelta(hours=12)  # Payme tranzaksiyasi shu vaqtda bajarilmasa, bekor qilinadi (sabab 4)
_lock = threading.Lock()


# --- cheklovlar ---

def limits(db: DB, t: Tenant) -> dict:
    """Mijozning hozirgi cheklovlari (tarif, sinov yoki cheksiz)."""
    if t.is_owner:  # platforma egasining o'z kanali
        return dict(UNLIMITED, name="Egasi · cheksiz")
    if t.status in ("trial", "setup"):  # anketasiz yangi kanal ham sinov limitlarini ko'radi (avval "Cheksiz" chiqardi)
        return dict(TRIAL)
    plan = db.plan(t.plan_code)
    if plan:
        return {"code": plan.code, "name": plan.name, "posts_per_day": plan.posts_per_day,
                "replies_per_day": plan.replies_per_day}
    return dict(UNLIMITED)  # tarifsiz to'langan (masalan, platforma egasining o'z kanali)


def effective(db: DB, t: Tenant) -> dict:
    """Sozlamalar tarif cheklovlari bilan: jadvalning ortiqcha qatorlari va izoh chegarasi kesiladi."""
    cfg = schedule.effective(t.settings)
    lim = limits(db, t)
    cfg["schedule"] = cfg["schedule"][: lim["posts_per_day"]]
    cfg["reply_limit"] = min(cfg["reply_limit"], lim["replies_per_day"])
    cfg["limits"] = lim
    return cfg


def price(plan_price: int, months: int) -> int:
    return plan_price * months


# --- Payme sozlamalari ---

PAYME_FIELDS = ("merchant_id", "key", "test", "mxik", "package_code", "vat")


def payme_settings(db: DB) -> dict:
    """Admin panelda saqlangan sozlamalar (bo'lmasa, muhit o'zgaruvchilari)."""
    env = {"merchant_id": os.environ.get("PAYME_MERCHANT_ID", ""), "key": os.environ.get("PAYME_SECRET_KEY", ""),
           "test": os.environ.get("PAYME_TEST_MODE", "") in ("1", "true", "yes"),
           "mxik": os.environ.get("PAYME_MXIK", ""), "package_code": os.environ.get("PAYME_PACKAGE_CODE", ""),
           "vat": int(os.environ.get("PAYME_VAT_PERCENT", "0") or 0)}
    stored = db.get_kv("payme")
    return {k: stored.get(k, env[k]) if stored.get(k) not in (None, "") else env[k] for k in PAYME_FIELDS}


def save_payme_settings(db: DB, data: dict) -> dict:
    cur = db.get_kv("payme")
    for k in ("merchant_id", "mxik", "package_code"):
        if isinstance(data.get(k), str):
            cur[k] = data[k].strip()[:100]
    if isinstance(data.get("key"), str) and data["key"].strip():  # bo'sh kalit eski kalitni o'chirmaydi
        cur["key"] = data["key"].strip()[:200]
    if isinstance(data.get("test"), bool):
        cur["test"] = data["test"]
    try:
        if "vat" in data:
            cur["vat"] = max(0, min(100, int(data["vat"])))
    except (TypeError, ValueError):
        pass
    db.set_kv("payme", cur)
    return public_payme_settings(db)


def public_payme_settings(db: DB) -> dict:
    s = payme_settings(db)
    return {**{k: s[k] for k in PAYME_FIELDS if k != "key"}, "key_set": bool(s["key"])}


def checkout_url(db: DB, order: Order, return_url: str = "") -> str:
    s = payme_settings(db)
    if not s["merchant_id"]:
        raise ValueError("Payme hali ulanmagan. Administratorga yozing.")
    params = f"m={s['merchant_id']};ac.order_id={order.ref};a={order.amount * 100};l=uz"
    if return_url:
        params += f";c={return_url}"
    base = "https://checkout.test.paycom.uz" if s["test"] else "https://checkout.paycom.uz"
    return f"{base}/{base64.b64encode(params.encode()).decode()}"


# --- obunani yoqish va qaytarish ---

def grant(db: DB, order: Order, notify=None) -> Tenant:
    """To'langan buyurtma: obuna muddati uzayadi va tarif o'rnatiladi."""
    days = DAYS_PER_MONTH * order.months
    t = db.extend(order.tenant_id, days)
    t = db.update_tenant(t.id, plan_code=order.plan_code)
    with db.session() as s:
        o = s.get(Order, order.id)
        o.days_granted = days
        s.commit()
    if notify:
        plan = db.plan(order.plan_code)
        name = plan.name if plan else order.plan_code
        notify(t.owner_id, f"✅ To'lov qabul qilindi! «{name}» tarifi {schedule.fmt_date(t.active_until)}gacha faol. Rahmat!")
        notify("admin", f"💰 To'lov: #{t.id} {t.channel_title} — «{name}», {order.months} oy, "
                        f"{order.amount:,} so'm".replace(",", " "))
    return t


def revoke(db: DB, order: Order, notify=None) -> None:
    """To'lov bekor qilinganda (pul qaytarilganda) berilgan kunlar qaytarib olinadi."""
    t = db.get_tenant(order.tenant_id)
    if t and t.paid_until and order.days_granted:
        db.update_tenant(t.id, paid_until=aware(t.paid_until) - timedelta(days=order.days_granted))
    if notify and t:
        notify("admin", f"↩️ To'lov bekor qilindi: #{t.id} {t.channel_title}, buyurtma {order.ref}")


# --- Payme Merchant API ---

ERRORS = {
    -31050: ("Buyurtma topilmadi", "Заказ не найден", "Order not found"),
    -31051: ("Buyurtma allaqachon ko'rib chiqilgan", "Заказ уже обработан", "Order already processed"),
    -31099: ("Buyurtma boshqa tranzaksiya bilan band", "Заказ занят другой транзакцией", "Order is busy"),
    -31001: ("Summa mos kelmadi", "Неверная сумма", "Incorrect amount"),
    -31003: ("Tranzaksiya topilmadi", "Транзакция не найдена", "Transaction not found"),
    -31008: ("Tranzaksiyani bajarib bo'lmaydi", "Невозможно выполнить операцию", "Unable to perform operation"),
    -32504: ("Ruxsat yo'q", "Недостаточно привилегий", "Insufficient privileges"),
    -32601: ("Metod topilmadi", "Метод не найден", "Method not found"),
    -32600: ("So'rov noto'g'ri", "Неверный запрос", "Invalid request"),
    -32700: ("JSON o'qilmadi", "Ошибка разбора JSON", "Parse error"),
    -32400: ("Tizim xatosi", "Системная ошибка", "System error"),
}


def _err(rid, code: int) -> dict:
    uz, ru, en = ERRORS[code]
    error = {"code": code, "message": {"uz": uz, "ru": ru, "en": en}}
    if -31099 <= code <= -31050:
        error["data"] = "order_id"
    return {"jsonrpc": "2.0", "id": rid, "error": error}


def _ok(rid, result: dict) -> dict:
    return {"jsonrpc": "2.0", "id": rid, "result": result}


def _ms(dt) -> int:
    return int(aware(dt).timestamp() * 1000) if dt else 0


def _state(o: Order) -> int:
    if o.status == "paid":
        return 2
    if o.status == "cancelled":
        return -2 if o.performed_at else -1
    return 1


class Payme:
    def __init__(self, db: DB, notify=None):
        self.db = db
        self.notify = notify  # notify(chat_id yoki "admin", matn)

    def check_auth(self, header: str) -> bool:
        key = payme_settings(self.db)["key"]
        if not key or not (header or "").startswith("Basic "):
            return False  # kalit sozlanmagan bo'lsa, hech kim o'tmaydi
        try:
            _, _, secret = base64.b64decode(header[6:]).decode().partition(":")
        except Exception:
            return False
        return hmac.compare_digest(secret.encode(), key.encode())

    def handle(self, body, auth_header: str) -> dict:
        if not isinstance(body, dict):
            return _err(None, -32600)
        rid, method, params = body.get("id"), body.get("method"), body.get("params")
        if not self.check_auth(auth_header):
            return _err(rid, -32504)
        fn = {"CheckPerformTransaction": self._check_perform, "CreateTransaction": self._create,
              "PerformTransaction": self._perform, "CancelTransaction": self._cancel,
              "CheckTransaction": self._check, "GetStatement": self._statement,
              "ChangePassword": self._change_password}.get(method)
        if not fn:
            return _err(rid, -32601)
        if not isinstance(params, dict):
            return _err(rid, -32600)
        try:
            with _lock, self.db.session() as s:
                return fn(rid, params, s)
        except Exception:
            log.exception("Payme %s so'rovida xato", method)
            return _err(rid, -32400)

    @staticmethod
    def _by_account(params: dict, s) -> Order | None:
        ref = str((params.get("account") or {}).get("order_id") or "").strip().lower()
        if not ref.startswith("s") or not ref[1:].isdigit():
            return None
        o = s.get(Order, int(ref[1:]))
        return o if o and o.method == "payme" else None

    @staticmethod
    def _by_tx(params: dict, s) -> Order | None:
        tx = params.get("id")
        return s.scalar(select(Order).where(Order.payme_transaction_id == tx)) if tx else None

    def _detail(self, o: Order) -> dict:
        cfg = payme_settings(self.db)
        plan = self.db.plan(o.plan_code)
        title = f"SMM agent obunasi: {plan.name if plan else o.plan_code}, {o.months} oy"
        return {"receipt_type": 0, "items": [{"title": title[:128], "price": o.amount * 100, "count": 1,
                                              "code": cfg["mxik"], "package_code": cfg["package_code"],
                                              "vat_percent": int(cfg["vat"] or 0)}]}

    def _check_perform(self, rid, params, s):
        o = self._by_account(params, s)
        if not o:
            return _err(rid, -31050)
        if o.status != "pending":
            return _err(rid, -31051)
        if o.payme_transaction_id:
            return _err(rid, -31099)
        if params.get("amount") != o.amount * 100:
            return _err(rid, -31001)
        return _ok(rid, {"allow": True, "detail": self._detail(o)})

    def _timed_out(self, o: Order) -> bool:
        return now() - aware(o.payme_created_at or o.created_at) > TIMEOUT

    def _create(self, rid, params, s):
        tx = params.get("id")
        o = self._by_account(params, s)
        if not o:
            return _err(rid, -31050)
        if tx and o.payme_transaction_id == tx:  # shu tranzaksiya qayta yuborildi
            if o.status != "pending":
                return _err(rid, -31008)
            if self._timed_out(o):
                self._do_cancel(o, 4, s)
                return _err(rid, -31008)
            return _ok(rid, {"create_time": _ms(o.payme_created_at), "transaction": o.ref, "state": 1})
        if o.payme_transaction_id:
            return _err(rid, -31099)
        if o.status != "pending":
            return _err(rid, -31051)
        if params.get("amount") != o.amount * 100:
            return _err(rid, -31001)
        o.payme_transaction_id, o.payme_created_at = tx, now()
        o.payme_time = params.get("time") if isinstance(params.get("time"), int) else None
        s.commit()
        return _ok(rid, {"create_time": _ms(o.payme_created_at), "transaction": o.ref, "state": 1})

    def _perform(self, rid, params, s):
        o = self._by_tx(params, s)
        if not o:
            return _err(rid, -31003)
        if o.status == "cancelled":
            return _err(rid, -31008)
        if o.status != "paid":
            if self._timed_out(o):
                self._do_cancel(o, 4, s)
                return _err(rid, -31008)
            o.status, o.performed_at = "paid", now()
            s.commit()
            grant(self.db, o, self.notify)
        return _ok(rid, {"transaction": o.ref, "perform_time": _ms(o.performed_at), "state": 2})

    def _do_cancel(self, o: Order, reason, s) -> None:
        was_paid = o.status == "paid"
        o.status, o.cancelled_at = "cancelled", now()
        o.cancel_reason = reason if isinstance(reason, int) else None
        s.commit()
        if was_paid:
            revoke(self.db, o, self.notify)

    def _cancel(self, rid, params, s):
        o = self._by_tx(params, s)
        if not o:
            return _err(rid, -31003)
        if o.status != "cancelled":
            self._do_cancel(o, params.get("reason"), s)
        return _ok(rid, {"transaction": o.ref, "cancel_time": _ms(o.cancelled_at), "state": _state(o)})

    def _info(self, o: Order) -> dict:
        return {"create_time": _ms(o.payme_created_at), "perform_time": _ms(o.performed_at),
                "cancel_time": _ms(o.cancelled_at), "transaction": o.ref, "state": _state(o),
                "reason": o.cancel_reason if o.status == "cancelled" else None}

    def _check(self, rid, params, s):
        o = self._by_tx(params, s)
        return _ok(rid, self._info(o)) if o else _err(rid, -31003)

    def _statement(self, rid, params, s):
        a, b = params.get("from"), params.get("to")
        if not all(isinstance(x, int) and not isinstance(x, bool) for x in (a, b)):
            return _err(rid, -32600)
        rows = [o for o in s.scalars(select(Order).where(Order.payme_transaction_id.is_not(None)))
                if a <= _ms(o.payme_created_at) <= b]
        rows.sort(key=lambda o: _ms(o.payme_created_at))
        return _ok(rid, {"transactions": [
            {"id": o.payme_transaction_id, "time": o.payme_time or _ms(o.payme_created_at), "amount": o.amount * 100,
             "account": {"order_id": o.ref}, **self._info(o)} for o in rows]})

    def _change_password(self, rid, params, s):
        pw = params.get("password")
        if not isinstance(pw, str) or not pw.strip() or len(pw) > 200:
            return _err(rid, -32600)
        save_payme_settings(self.db, {"key": pw})
        log.warning("Payme kaliti ChangePassword orqali almashtirildi")
        return _ok(rid, {"success": True})
