"""Rejalashtiruvchi: har daqiqada barcha faol mijozlarning jadvalini tekshiradi va vaqti kelgan postni chiqaradi.

Bir vaqt uchun ikki marta post chiqmaydi: vaqt bazada band qilinadi (tenant, kun, vaqt — yagona).
Obuna tugashidan oldin va tugaganda egasiga eslatma yuboriladi.
"""
import logging
import threading
from datetime import datetime, timedelta

from . import billing, config, schedule
from .db import DB, Tenant, local_day, now

log = logging.getLogger("smm-agent")
TICK = 60  # soniya
REMIND_BEFORE = timedelta(days=3)


class Scheduler:
    def __init__(self, bot, db: DB, jobs, clock=now):
        self.bot, self.db, self.jobs, self.clock = bot, db, jobs, clock
        self._stop = threading.Event()

    def tick(self) -> list:
        """Bitta tekshiruv. Ishga tushirilgan ishlar (future) ro'yxatini qaytaradi."""
        at = self.clock()
        started = []
        for t in self.db.tenants():
            try:
                self._remind(t, at)
                if not t.is_active(at):
                    continue
                cfg = billing.effective(self.db, t)
                if not cfg["auto_posts"]:
                    continue
                day = local_day(at)
                slot = schedule.due_slot(cfg["schedule"], at.astimezone(config.TZ), self.db.slots_taken(t.id, day))
                if not slot:
                    continue
                post_id = self.db.claim_slot(t.id, day, slot["time"], slot["kind"])
                if post_id:
                    started.append(self.jobs.submit(self._run, t.id, slot, post_id))
            except Exception:
                log.exception("Mijoz #%s jadvali tekshirilmadi", t.id)
        return started

    def _run(self, tenant_id: int, slot: dict, post_id: int) -> None:
        t = self.db.get_tenant(tenant_id)
        try:
            self.bot.auto_post(t, slot["kind"], slot=slot["time"], post_id=post_id)
        except Exception as e:
            log.exception("Mijoz #%s posti chiqmadi", tenant_id)
            self.db.fail_post(post_id)
            self.bot.notify(t.owner_id, f"⚠️ {slot['time']} dagi post kanalga chiqmadi: {str(e)[:200]}")
            self.bot.notify(self.bot.admin, f"⚠️ #{t.id} {t.channel_title}: {slot['time']} posti chiqmadi: {str(e)[:300]}")

    def _remind(self, t: Tenant, at: datetime) -> None:
        until = t.active_until
        if not until or t.removed or not t.brand or t.is_owner:
            return
        meta = t.meta or {}
        stamp = until.isoformat()
        if at < until <= at + REMIND_BEFORE and meta.get("reminded") != stamp:
            days = max(1, (until - at).days + (1 if (until - at).seconds else 0))
            self.bot.notify(t.owner_id, f"⏰ Obunangiz {schedule.fmt_date(until)} kuni tugaydi ({days} kun qoldi). "
                                        "Postlar to'xtab qolmasligi uchun oldindan yangilang: Panel → Obuna.")
            self.db.merge_json(t.id, "meta", {"reminded": stamp})
        elif until <= at and meta.get("expired") != stamp:
            self.bot.notify(t.owner_id, "⛔ Obuna muddati tugadi: postlar va izohlarga javob to'xtatildi. "
                                        "Davom ettirish uchun: Panel → Obuna.")
            self.bot.notify(self.bot.admin, f"⛔ #{t.id} {t.channel_title}: obuna tugadi")
            self.db.merge_json(t.id, "meta", {"expired": stamp})

    def run_forever(self) -> None:
        while not self._stop.is_set():
            try:
                self.tick()
            except Exception:
                log.exception("Rejalashtiruvchi xatosi")
            self._stop.wait(TICK)

    def stop(self) -> None:
        self._stop.set()
