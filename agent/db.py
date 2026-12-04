"""Ma'lumotlar bazasi: mijozlar (kanallar), postlar, izohlarga javoblar va Claude xarajati.

Serverda DATABASE_URL (Postgres), testlarda va lokal ishda SQLite ishlatiladi.
"""
from datetime import datetime, timedelta, timezone

from sqlalchemy import (JSON, BigInteger, Boolean, DateTime, Float, ForeignKey, Integer, String, Text,
                        UniqueConstraint, create_engine, func, inspect, select, text)
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, sessionmaker
from sqlalchemy.pool import StaticPool

from . import config

UTC = timezone.utc

# Narxlar: 1 mln token uchun dollar (kiritish, chiqarish). Fikrlash tokenlari chiqarishga kiradi.
PRICES = {"claude-haiku-5-5": (0.10, 0.50), "claude-sonnet-5-5": (2.0, 10.0), "claude-opus-5-5": (4.0, 20.0)}


def now() -> datetime:
    return datetime.now(UTC)


def aware(dt: datetime | None) -> datetime | None:
    """SQLite vaqt zonasini saqlamaydi: hammasini UTC deb qabul qilamiz."""
    if dt is None:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=UTC)


def local_day(dt: datetime | None = None) -> str:
    return (dt or now()).astimezone(config.TZ).strftime("%Y-%m-%d")


class Base(DeclarativeBase):
    pass


class Tenant(Base):
    """Bitta mijoz = bitta Telegram kanal (va unga ulangan izohlar guruhi)."""
    __tablename__ = "tenants"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    owner_id: Mapped[int] = mapped_column(BigInteger, index=True)
    owner_name: Mapped[str] = mapped_column(String(200), default="")
    channel_id: Mapped[int] = mapped_column(BigInteger, unique=True)
    channel_username: Mapped[str] = mapped_column(String(100), default="")
    channel_title: Mapped[str] = mapped_column(String(300), default="")
    group_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True, index=True)
    brand: Mapped[dict] = mapped_column(JSON, default=dict)
    settings: Mapped[dict] = mapped_column(JSON, default=dict)
    meta: Mapped[dict] = mapped_column(JSON, default=dict)  # eslatmalar yuborilgani va boshqa belgilar
    trial_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    paid_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    removed: Mapped[bool] = mapped_column(Boolean, default=False)  # bot kanaldan chiqarilgan
    plan_code: Mapped[str | None] = mapped_column(String(20), nullable=True)  # sotib olingan tarif
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)

    @property
    def active_until(self) -> datetime | None:
        dates = [d for d in (aware(self.trial_until), aware(self.paid_until)) if d]
        return max(dates) if dates else None

    @property
    def is_owner(self) -> bool:
        """Platforma egasining o'z kanali: obuna kerak emas."""
        return self.owner_id == config.platform_owner()

    def is_active(self, at: datetime | None = None) -> bool:
        if self.is_owner:
            return bool(not self.removed and self.brand)
        until = self.active_until
        return bool(until and until > (at or now()) and not self.removed and self.brand)

    @property
    def status(self) -> str:
        if self.removed:
            return "removed"
        if not self.brand:
            return "setup"  # brend anketasi to'ldirilmagan
        if self.is_owner:
            return "owner"  # platforma egasining kanali: obunasiz
        if not self.is_active():
            return "expired"
        paid = aware(self.paid_until)
        return "active" if paid and paid > now() else "trial"

    @property
    def channel_ref(self) -> str:
        return f"@{self.channel_username}" if self.channel_username else str(self.channel_id)

    def link(self, mid: int) -> str:
        if self.channel_username:
            return f"https://t.me/{self.channel_username}/{mid}"
        return f"https://t.me/c/{str(self.channel_id).removeprefix('-100')}/{mid}"


class Post(Base):
    __tablename__ = "posts"
    __table_args__ = (UniqueConstraint("tenant_id", "day", "slot", name="uq_post_slot"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    tenant_id: Mapped[int] = mapped_column(ForeignKey("tenants.id", ondelete="CASCADE"), index=True)
    day: Mapped[str] = mapped_column(String(10))
    slot: Mapped[str | None] = mapped_column(String(5), nullable=True)  # jadvaldagi vaqt; qo'lda bo'lsa None
    kind: Mapped[str] = mapped_column(String(10), default="post")
    auto: Mapped[bool] = mapped_column(Boolean, default=False)
    status: Mapped[str] = mapped_column(String(10), default="done")  # pending / done / failed
    key: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    mids: Mapped[list] = mapped_column(JSON, default=list)
    preview: Mapped[str] = mapped_column(Text, default="")
    details: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class Reply(Base):
    __tablename__ = "replies"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    tenant_id: Mapped[int] = mapped_column(ForeignKey("tenants.id", ondelete="CASCADE"), index=True)
    day: Mapped[str] = mapped_column(String(10), index=True)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    data: Mapped[dict] = mapped_column(JSON, default=dict)


class Usage(Base):
    """Har bir Claude so'rovining xarajati (mijoz bo'yicha)."""
    __tablename__ = "usage"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    tenant_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    day: Mapped[str] = mapped_column(String(10), index=True)
    model: Mapped[str] = mapped_column(String(50))
    input_tokens: Mapped[int] = mapped_column(Integer, default=0)
    output_tokens: Mapped[int] = mapped_column(Integer, default=0)
    cost: Mapped[float] = mapped_column(Float, default=0.0)


class Plan(Base):
    """Tarif: oylik narx (so'm) va cheklovlar. Admin panelda o'zgartiriladi."""
    __tablename__ = "plans"
    code: Mapped[str] = mapped_column(String(20), primary_key=True)
    name: Mapped[str] = mapped_column(String(60))
    price: Mapped[int] = mapped_column(Integer)            # so'm / oy
    posts_per_day: Mapped[int] = mapped_column(Integer)
    replies_per_day: Mapped[int] = mapped_column(Integer)
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    sort: Mapped[int] = mapped_column(Integer, default=0)


class Order(Base):
    """Obuna xaridi (Payme orqali yoki admin qo'lda)."""
    __tablename__ = "orders"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    tenant_id: Mapped[int] = mapped_column(ForeignKey("tenants.id", ondelete="CASCADE"), index=True)
    plan_code: Mapped[str] = mapped_column(String(20))
    months: Mapped[int] = mapped_column(Integer, default=1)
    amount: Mapped[int] = mapped_column(Integer)            # so'm
    method: Mapped[str] = mapped_column(String(10), default="payme")
    status: Mapped[str] = mapped_column(String(10), default="pending")  # pending / paid / cancelled
    payme_transaction_id: Mapped[str | None] = mapped_column(String(64), nullable=True, unique=True)
    payme_created_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    payme_time: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    performed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    cancel_reason: Mapped[int | None] = mapped_column(Integer, nullable=True)
    days_granted: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)

    @property
    def ref(self) -> str:
        return f"s{self.id}"


class KV(Base):
    """Platforma sozlamalari (Payme kassasi va h.k.)."""
    __tablename__ = "app_settings"
    key: Mapped[str] = mapped_column(String(50), primary_key=True)
    value: Mapped[dict] = mapped_column(JSON, default=dict)


DEFAULT_PLANS = [
    {"code": "start", "name": "Boshlang'ich", "price": 49_000, "posts_per_day": 2, "replies_per_day": 30, "sort": 1},
    {"code": "standard", "name": "Standart", "price": 99_000, "posts_per_day": 4, "replies_per_day": 100, "sort": 2},
    {"code": "pro", "name": "Pro", "price": 179_000, "posts_per_day": 8, "replies_per_day": 300, "sort": 3},
]


def cost_of(model: str, input_tokens: int, output_tokens: int) -> float:
    pin, pout = PRICES.get(model, PRICES["claude-sonnet-5-5"])
    return (input_tokens * pin + output_tokens * pout) / 1_000_000


def _url(url: str) -> str:
    for prefix in ("postgres://", "postgresql://"):
        if url.startswith(prefix):
            return "postgresql+psycopg://" + url[len(prefix):]
    return url


class DB:
    def __init__(self, url: str = "sqlite://"):
        url = _url(url)
        if url.startswith("sqlite"):
            kw = {"connect_args": {"check_same_thread": False}}
            if url in ("sqlite://", "sqlite:///:memory:"):
                kw["poolclass"] = StaticPool
        else:
            kw = {"pool_pre_ping": True, "pool_size": 5, "max_overflow": 5, "pool_recycle": 300}
        self.engine = create_engine(url, **kw)
        Base.metadata.create_all(self.engine)
        self._add_missing_columns()
        self.session = sessionmaker(self.engine, expire_on_commit=False)
        self._seed_plans()

    def _add_missing_columns(self) -> None:
        """Mavjud jadvallarga keyin qo'shilgan ustunlarni qo'shadi (create_all buni qilmaydi)."""
        insp = inspect(self.engine)
        for table in Base.metadata.sorted_tables:
            if not insp.has_table(table.name):
                continue
            have = {c["name"] for c in insp.get_columns(table.name)}
            for col in table.columns:
                if col.name not in have and col.nullable:
                    ddl = col.type.compile(dialect=self.engine.dialect)
                    with self.engine.begin() as conn:
                        conn.execute(text(f'ALTER TABLE {table.name} ADD COLUMN {col.name} {ddl}'))

    def _seed_plans(self) -> None:
        with self.session() as s:
            if not s.scalar(select(func.count()).select_from(Plan)):
                s.add_all(Plan(**p) for p in DEFAULT_PLANS)
                s.commit()

    # --- mijozlar ---
    def get_tenant(self, tenant_id: int) -> Tenant | None:
        with self.session() as s:
            return s.get(Tenant, tenant_id)

    def tenant_by_channel(self, channel_id: int) -> Tenant | None:
        with self.session() as s:
            return s.scalar(select(Tenant).where(Tenant.channel_id == channel_id))

    def tenant_by_group(self, group_id: int) -> Tenant | None:
        with self.session() as s:
            return s.scalar(select(Tenant).where(Tenant.group_id == group_id, Tenant.removed.is_(False)))

    def tenant_by_owner(self, owner_id: int) -> Tenant | None:
        """Egasining kanali (bir nechta bo'lsa, oxirgi ulangani)."""
        with self.session() as s:
            return s.scalar(select(Tenant).where(Tenant.owner_id == owner_id, Tenant.removed.is_(False))
                            .order_by(Tenant.id.desc()))

    def tenants_by_owner(self, owner_id: int) -> list[Tenant]:
        """Egasining barcha ulangan kanallari, oxirgi ulangani birinchi."""
        with self.session() as s:
            return list(s.scalars(select(Tenant).where(Tenant.owner_id == owner_id, Tenant.removed.is_(False))
                                  .order_by(Tenant.id.desc())))

    def tenants(self) -> list[Tenant]:
        with self.session() as s:
            return list(s.scalars(select(Tenant).order_by(Tenant.id)))

    def active_tenants(self, at: datetime | None = None) -> list[Tenant]:
        return [t for t in self.tenants() if t.is_active(at)]

    def link_channel(self, channel_id: int, owner_id: int, owner_name: str = "", username: str = "",
                     title: str = "", group_id: int | None = None) -> tuple[Tenant, bool]:
        """Kanalni mijozga bog'laydi. (mijoz, yangimi) qaytaradi. Sinov muddati anketa to'ldirilganda boshlanadi."""
        with self.session() as s:
            t = s.scalar(select(Tenant).where(Tenant.channel_id == channel_id))
            created = t is None
            if created:
                t = Tenant(channel_id=channel_id, owner_id=owner_id, brand={}, settings={}, meta={})
                s.add(t)
            t.owner_id, t.removed = owner_id, False
            t.owner_name = owner_name or t.owner_name
            t.channel_username, t.channel_title = username or "", title or t.channel_title
            if group_id:
                t.group_id = group_id
            s.commit()
            return t, created

    def update_tenant(self, tenant_id: int, **fields) -> Tenant | None:
        with self.session() as s:
            t = s.get(Tenant, tenant_id)
            if not t:
                return None
            for k, v in fields.items():
                setattr(t, k, v)
            s.commit()
            return t

    def merge_json(self, tenant_id: int, field: str, changes: dict) -> Tenant | None:
        t = self.get_tenant(tenant_id)
        return self.update_tenant(tenant_id, **{field: {**(getattr(t, field) or {}), **changes}}) if t else None

    def save_brand(self, tenant_id: int, brand: dict, trial_days: int = 3) -> Tenant | None:
        """Brend anketasini saqlaydi; birinchi marta to'ldirilsa, bepul sinov boshlanadi."""
        t = self.get_tenant(tenant_id)
        if not t:
            return None
        fields = {"brand": brand}
        if t.trial_until is None and t.paid_until is None and not t.is_owner:
            fields["trial_until"] = now() + timedelta(days=trial_days)
        return self.update_tenant(tenant_id, **fields)

    def extend(self, tenant_id: int, days: int) -> Tenant | None:
        """To'langan muddatni uzaytiradi (hozirgi muddat tugamagan bo'lsa, uning oxiridan)."""
        t = self.get_tenant(tenant_id)
        if not t:
            return None
        start = max(d for d in (now(), aware(t.paid_until), aware(t.trial_until)) if d)
        return self.update_tenant(tenant_id, paid_until=start + timedelta(days=days))

    # --- postlar ---
    def claim_slot(self, tenant_id: int, day: str, slot: str, kind: str) -> int | None:
        """Jadvaldagi vaqtni band qiladi. Shu kun shu vaqt uchun post allaqachon bo'lsa, None."""
        with self.session() as s:
            p = Post(tenant_id=tenant_id, day=day, slot=slot, kind=kind, auto=True, status="pending",
                     mids=[], details={})
            s.add(p)
            try:
                s.commit()
            except IntegrityError:
                s.rollback()
                return None
            return p.id

    def finish_post(self, post_id: int | None, tenant_id: int, *, kind: str, preview: str, mids: list,
                    details: dict | None = None, auto: bool = False, key: str | None = None) -> int:
        with self.session() as s:
            p = s.get(Post, post_id) if post_id else None
            if p is None:
                p = Post(tenant_id=tenant_id, day=local_day(), auto=auto)
                s.add(p)
            p.kind, p.status, p.key = kind, "done", key
            p.preview, p.mids, p.details = " ".join(preview.split())[:300], list(mids), details or {}
            s.commit()
            return p.id

    def import_post(self, tenant_id: int, entry: dict) -> None:
        """Eski tarix faylidagi yozuvni ko'chiradi (bir xil vaqt band bo'lsa, o'tkazib yuboradi)."""
        with self.session() as s:
            s.add(Post(tenant_id=tenant_id, day=str(entry.get("date") or local_day()), slot=entry.get("slot"),
                       kind=entry.get("kind") or "post", auto=bool(entry.get("auto")), status="done",
                       key=entry.get("key"), mids=list(entry.get("mids") or []),
                       preview=" ".join(str(entry.get("preview") or "").split())[:300],
                       details=entry.get("details") or {}))
            try:
                s.commit()
            except IntegrityError:
                s.rollback()

    def fail_post(self, post_id: int) -> None:
        with self.session() as s:
            p = s.get(Post, post_id)
            if p:
                p.status = "failed"
                s.commit()

    def slot_posts(self, tenant_id: int, day: str) -> list[Post]:
        """Kunning jadvaldagi postlari (har qanday holatda): panel vaqt chizig'i uchun."""
        with self.session() as s:
            return list(s.scalars(select(Post).where(Post.tenant_id == tenant_id, Post.day == day,
                                                     Post.slot.is_not(None))))

    def posts(self, tenant_id: int, limit: int = 30) -> list[Post]:
        with self.session() as s:
            return list(s.scalars(select(Post).where(Post.tenant_id == tenant_id, Post.status == "done")
                                  .order_by(Post.id.desc()).limit(limit)))

    def recent_previews(self, tenant_id: int, n: int = 15) -> list[str]:
        return [p.preview for p in reversed(self.posts(tenant_id, n)) if p.preview]

    def post_by_mid(self, tenant_id: int, mid: int) -> Post | None:
        for p in self.posts(tenant_id, 300):
            if mid in (p.mids or []):
                return p
        return None

    def slots_taken(self, tenant_id: int, day: str) -> set[str]:
        with self.session() as s:
            return set(s.scalars(select(Post.slot).where(Post.tenant_id == tenant_id, Post.day == day,
                                                         Post.slot.is_not(None))))

    def published(self, tenant_id: int, key: str) -> bool:
        with self.session() as s:
            return bool(s.scalar(select(func.count()).select_from(Post)
                                 .where(Post.tenant_id == tenant_id, Post.key == key, Post.status == "done")))

    def posts_today(self, tenant_id: int) -> int:
        with self.session() as s:
            return s.scalar(select(func.count()).select_from(Post).where(
                Post.tenant_id == tenant_id, Post.day == local_day(), Post.status == "done")) or 0

    # --- izohlar ---
    def log_reply(self, tenant_id: int, item: dict) -> None:
        with self.session() as s:
            s.add(Reply(tenant_id=tenant_id, day=local_day(), data=item))
            s.commit()

    def replies(self, tenant_id: int, limit: int = 50) -> list[dict]:
        with self.session() as s:
            rows = s.scalars(select(Reply).where(Reply.tenant_id == tenant_id).order_by(Reply.id.desc()).limit(limit))
            return [{**r.data, "at": aware(r.at).isoformat(timespec="seconds"), "day": r.day} for r in rows]

    def replies_today(self, tenant_id: int) -> dict:
        with self.session() as s:
            rows = s.scalars(select(Reply).where(Reply.tenant_id == tenant_id, Reply.day == local_day()))
            statuses = [r.data.get("status", "") for r in rows]
        out = {"total": len(statuses), "replied": 0, "silent": 0, "escalated": 0, "error": 0}
        for st in statuses:
            out[st] = out.get(st, 0) + 1
        return out

    # --- xarajat ---
    def add_usage(self, tenant_id: int | None, model: str, input_tokens: int, output_tokens: int) -> None:
        with self.session() as s:
            s.add(Usage(tenant_id=tenant_id, day=local_day(), model=model, input_tokens=input_tokens,
                        output_tokens=output_tokens, cost=cost_of(model, input_tokens, output_tokens)))
            s.commit()

    def cost_since(self, since_day: str, tenant_id: int | None = None) -> float:
        with self.session() as s:
            q = select(func.coalesce(func.sum(Usage.cost), 0.0)).where(Usage.day >= since_day)
            if tenant_id is not None:
                q = q.where(Usage.tenant_id == tenant_id)
            return float(s.scalar(q) or 0.0)

    def cost_by_tenant(self, since_day: str) -> dict[int | None, float]:
        with self.session() as s:
            rows = s.execute(select(Usage.tenant_id, func.sum(Usage.cost)).where(Usage.day >= since_day)
                             .group_by(Usage.tenant_id))
            return {tid: float(c or 0) for tid, c in rows}


    # --- tariflar ---
    def plans(self, only_active: bool = False) -> list[Plan]:
        with self.session() as s:
            q = select(Plan).order_by(Plan.sort, Plan.price)
            if only_active:
                q = q.where(Plan.active.is_(True))
            return list(s.scalars(q))

    def plan(self, code: str | None) -> Plan | None:
        if not code:
            return None
        with self.session() as s:
            return s.get(Plan, code)

    def update_plan(self, code: str, **fields) -> Plan | None:
        with self.session() as s:
            p = s.get(Plan, code)
            if not p:
                return None
            for k, v in fields.items():
                setattr(p, k, v)
            s.commit()
            return p

    # --- sozlamalar (kalit → JSON) ---
    def get_kv(self, key: str) -> dict:
        with self.session() as s:
            row = s.get(KV, key)
            return dict(row.value or {}) if row else {}

    def set_kv(self, key: str, value: dict) -> None:
        with self.session() as s:
            row = s.get(KV, key)
            if row:
                row.value = dict(value)
            else:
                s.add(KV(key=key, value=dict(value)))
            s.commit()

    # --- buyurtmalar ---
    def create_order(self, tenant_id: int, plan_code: str, months: int, amount: int, method: str = "payme") -> Order:
        with self.session() as s:
            o = Order(tenant_id=tenant_id, plan_code=plan_code, months=months, amount=amount, method=method)
            s.add(o)
            s.commit()
            return o

    def get_order(self, order_id: int) -> Order | None:
        with self.session() as s:
            return s.get(Order, order_id)

    def orders(self, tenant_id: int | None = None, limit: int = 100) -> list[Order]:
        with self.session() as s:
            q = select(Order).order_by(Order.id.desc()).limit(limit)
            if tenant_id is not None:
                q = q.where(Order.tenant_id == tenant_id)
            return list(s.scalars(q))

    def has_paid_orders(self, tenant_id: int) -> bool:
        with self.session() as s:
            return s.scalar(select(Order.id).where(Order.tenant_id == tenant_id, Order.status == "paid").limit(1)) is not None

    def revenue_since(self, since: datetime) -> int:
        with self.session() as s:
            rows = s.scalars(select(Order).where(Order.status == "paid"))
            return sum(o.amount for o in rows if o.performed_at and aware(o.performed_at) >= since)


_db: DB | None = None


def get() -> DB:
    global _db
    if _db is None:
        _db = DB(config.database_url() or f"sqlite:///{config.ROOT / 'data' / 'local.db'}")
    return _db


def reset(new: DB | None = None) -> None:
    """Testlar uchun."""
    global _db
    _db = new
