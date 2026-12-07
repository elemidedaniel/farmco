"""HTTP API. Roles: cashier, manager, owner. Costs and profit are only ever returned to manager and owner."""
from __future__ import annotations

import os
import secrets
from datetime import date, datetime, timedelta
from pathlib import Path
from decimal import Decimal

from fastapi import APIRouter, Depends, Query, Request, Response
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from . import backup, clock, security, orders as orders_svc, pricing, preorders as pre_svc, receipts, reports
from .constants import CATEGORIES, DEFAULT_SETTINGS, PAYMENT_METHODS, ROLES, SEGMENTS
from .errors import BusinessError
from .models import Alert, Customer, Order, Preorder, Price, Product, SecurityEvent, Shift, User
from .security import (
    COOKIE, authenticate, create_session, current_user, end_session, get_db,
    hash_pin, is_manager, require_manager, require_owner,
)
from .views import local_iso, order_out, preorder_out, product_out, shift_out

router = APIRouter(prefix="/api")


def user_out(u: User) -> dict:
    return {"id": u.id, "username": u.username, "full_name": u.full_name, "role": u.role, "active": u.active, "must_change": u.must_change}


# ================================================================ setup and login
class SetupIn(BaseModel):
    business_name: str = Field(min_length=2, max_length=80)
    full_name: str = Field(min_length=2, max_length=80)
    username: str = Field(min_length=3, max_length=40, pattern=r"^[A-Za-z0-9._-]+$")
    pin: str
    setup_code: str = ""


class LoginIn(BaseModel):
    username: str
    pin: str


class ChangePinIn(BaseModel):
    current: str
    new: str


@router.get("/setup/status")
def setup_status(db: Session = Depends(get_db)) -> dict:
    return {"needs_setup": db.scalar(select(func.count(User.id))) == 0, "business_name": pricing.get_setting(db, "business_name")}


@router.post("/setup")
def setup(data: SetupIn, request: Request, response: Response, db: Session = Depends(get_db)) -> dict:
    """Creating the owner needs the setup code that FarmCo shows on the computer it runs on, so a stranger who reaches the page first cannot take over."""
    if db.scalar(select(func.count(User.id))):
        raise BusinessError("FarmCo is already set up.", 409)
    ip = security.client_ip(request)
    recent = db.scalar(select(func.count(SecurityEvent.id)).where(SecurityEvent.kind == "setup_fail", SecurityEvent.at > clock.utcnow() - timedelta(minutes=15)))
    if recent >= 5:
        raise BusinessError("Too many wrong setup codes. Wait 15 minutes, or restart FarmCo to get a new code.", 429)
    expected = setup_code_for(request.app)
    if not expected or not secrets.compare_digest(data.setup_code.strip().upper().replace(" ", ""), expected):
        security.log_event(db, "setup_fail", data.username, ip, detail="wrong setup code")
        db.commit()
        raise BusinessError("The setup code is wrong. It is shown in the window where FarmCo is running, and saved in the file data/setup-code.txt.", 403)
    security.check_credential(data.pin, "owner", data.username, data.full_name)
    owner = User(username=data.username.lower(), full_name=data.full_name.strip(), role="owner", pin_hash=hash_pin(data.pin))
    db.add(owner)
    db.flush()
    pricing.set_setting(db, "business_name", data.business_name.strip())
    pricing.seed_catalogue(db, owner)
    security.log_event(db, "owner_created", owner.username, ip, actor_id=owner.id)
    db.commit()
    request.app.state.setup_code = None
    path = getattr(request.app.state, "setup_code_file", None)
    if path:
        try:
            Path(path).unlink(missing_ok=True)
        except OSError:
            pass
    _login_cookie(request, response, db, owner)
    return user_out(owner)


def setup_code_for(app) -> str | None:
    """The one-time code that allows the first owner to be created. New each time FarmCo starts, until the owner exists."""
    if getattr(app.state, "setup_code", None):
        return app.state.setup_code
    code = (os.getenv("FARMCO_SETUP_CODE") or "").strip().upper().replace("-", "") or "".join(secrets.choice(security._ALPHABET) for _ in range(8))
    app.state.setup_code = f"{code[:4]}-{code[4:]}" if len(code) == 8 else code
    return app.state.setup_code


def _login_cookie(request: Request, response: Response, db: Session, user: User) -> None:
    token = create_session(db, user)
    secure = request.url.scheme == "https" or request.headers.get("x-forwarded-proto") == "https"
    response.set_cookie(COOKIE, token, httponly=True, samesite="strict", secure=secure, max_age=12 * 3600, path="/")


@router.post("/auth/login")
def login(data: LoginIn, request: Request, response: Response, db: Session = Depends(get_db)) -> dict:
    user = authenticate(db, data.username, data.pin, security.client_ip(request))
    db.commit()
    _login_cookie(request, response, db, user)
    return user_out(user)


@router.post("/auth/change-pin")
def change_pin(data: ChangePinIn, request: Request, user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    ip = security.client_ip(request)
    if not security.verify_pin(data.current, user.pin_hash):
        security.log_event(db, "login_fail", user.username, ip, detail="wrong current PIN when changing it")
        db.commit()
        raise BusinessError("Your current PIN is wrong.", 400)
    if data.new == data.current:
        raise BusinessError("Choose a new PIN that is different from the old one.")
    security.check_credential(data.new, user.role, user.username, user.full_name)
    user.pin_hash, user.must_change = hash_pin(data.new), False
    security.revoke_sessions(db, user.id, keep_token=request.cookies.get(COOKIE))      # every other device is signed out
    security.log_event(db, "pin_changed", user.username, ip, actor_id=user.id, detail="by the person themselves")
    db.commit()
    return user_out(user)


@router.post("/auth/logout")
def logout(request: Request, response: Response, db: Session = Depends(get_db)) -> dict:
    end_session(db, request.cookies.get(COOKIE))
    response.delete_cookie(COOKIE, path="/")
    return {"ok": True}


@router.get("/auth/status")
def auth_status(request: Request, db: Session = Depends(get_db)) -> dict:
    """Lets the page ask "am I signed in?" without an error in the browser console."""
    try:
        current_user(request, db)
        return {"signed_in": True}
    except BusinessError:
        return {"signed_in": False}


@router.get("/auth/me")
def me(user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    shift = orders_svc.open_shift_for(db, user)
    return {
        **user_out(user),
        "business_name": pricing.get_setting(db, "business_name"),
        "open_shift_id": shift.id if shift else None,
        "timezone": str(clock.TZ),
        "payment_methods": list(PAYMENT_METHODS),
        "preorder_terms": pre_svc.terms_text(db),
    }


# ================================================================ catalogue
class ProductIn(BaseModel):
    name: str
    family: str | None = None
    category: str
    sale_unit: str
    base_unit: str | None = None
    base_per_sale_unit: int = Field(1, ge=1)
    allow_fraction: bool = True
    price_per_base_kobo: int | None = Field(None, gt=0)


class ProductPatch(BaseModel):
    name: str | None = None
    active: bool | None = None
    sort_order: int | None = None


class PriceIn(BaseModel):
    price_kobo: int = Field(gt=0)
    reason: str = ""


class CostIn(BaseModel):
    cost_kobo: int = Field(ge=0)


@router.get("/products")
def list_products(user: User = Depends(current_user), db: Session = Depends(get_db)) -> list[dict]:
    q = select(Product).order_by(Product.sort_order, Product.name)
    if not is_manager(user):
        q = q.where(Product.active.is_(True))
    return [product_out(db, p, show_cost=is_manager(user)) for p in db.scalars(q)]


@router.get("/meta")
def meta(user: User = Depends(current_user)) -> dict:
    from .production import EXPENSE_CATEGORIES, RECORD_KINDS

    return {"categories": list(CATEGORIES), "segments": list(SEGMENTS), "roles": list(ROLES), "payment_methods": list(PAYMENT_METHODS),
            "expense_categories": list(EXPENSE_CATEGORIES), "movement_kinds": list(RECORD_KINDS), "event_kinds": ["festival", "promotion", "closure", "other"]}


@router.post("/products")
def add_product(data: ProductIn, user: User = Depends(require_manager), db: Session = Depends(get_db)) -> dict:
    product = pricing.create_product(db, data.name, data.family, data.category, data.sale_unit, data.base_unit, data.base_per_sale_unit, data.allow_fraction)
    if data.price_per_base_kobo:
        pricing.set_price(db, product, data.price_per_base_kobo, user, "Starting price")
    db.commit()
    return product_out(db, product, True)


@router.patch("/products/{product_id}")
def patch_product(product_id: int, data: ProductPatch, user: User = Depends(require_manager), db: Session = Depends(get_db)) -> dict:
    product = db.get(Product, product_id) or _missing("Product")
    if data.name is not None:
        name = data.name.strip()
        if not name:
            raise BusinessError("Give the product a name.")
        clash = db.scalar(select(Product).where(Product.name == name, Product.id != product.id))
        if clash:
            raise BusinessError(f"A product named {name} already exists.")
        product.name = name
    if data.active is not None:
        product.active = data.active  # products are switched off, never deleted: old orders still point at them
    if data.sort_order is not None:
        product.sort_order = data.sort_order
    db.commit()
    return product_out(db, product, True)


@router.put("/products/{product_id}/price")
def put_price(product_id: int, data: PriceIn, user: User = Depends(require_manager), db: Session = Depends(get_db)) -> dict:
    product = db.get(Product, product_id) or _missing("Product")
    pricing.set_price(db, product, data.price_kobo, user, data.reason)
    db.commit()
    return product_out(db, product, True)


@router.put("/products/{product_id}/cost")
def put_cost(product_id: int, data: CostIn, user: User = Depends(require_manager), db: Session = Depends(get_db)) -> dict:
    product = db.get(Product, product_id) or _missing("Product")
    pricing.set_cost(db, product, data.cost_kobo, user)
    db.commit()
    return product_out(db, product, True)


@router.get("/price-log")
def price_log(limit: int = 100, user: User = Depends(require_manager), db: Session = Depends(get_db)) -> list[dict]:
    names = {u.id: u.full_name for u in db.scalars(select(User))}
    rows = db.scalars(select(Price).order_by(Price.effective_from.desc(), Price.id.desc()).limit(min(limit, 500)))
    return [
        {"at": local_iso(p.effective_from), "product": p.product.name, "base_unit": p.product.base_unit, "old_kobo": p.prev_price_kobo,
         "new_kobo": p.price_kobo, "by": names.get(p.set_by, ""), "reason": p.reason, "large": p.large_change}
        for p in rows
    ]


def _missing(what: str):
    raise BusinessError(f"{what} not found.", 404)


class CustomerIn(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    phone: str = ""
    segment: str = "walk-in"


@router.get("/customers")
def find_customers(q: str = "", user: User = Depends(current_user), db: Session = Depends(get_db)) -> list[dict]:
    stmt = select(Customer).order_by(Customer.name).limit(20)
    if q.strip():
        like = f"%{q.strip()}%"
        stmt = stmt.where(Customer.name.ilike(like) | Customer.phone.ilike(like))
    from . import credit

    owing = credit.owing_map(db)
    return [{"id": c.id, "name": c.name, "phone": c.phone, "segment": c.segment, "credit_limit_kobo": c.credit_limit_kobo,
             "owing_kobo": owing.get(c.id, {}).get("owing_kobo", 0)} for c in db.scalars(stmt)]


@router.post("/customers")
def add_customer(data: CustomerIn, user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    c = Customer(name=data.name.strip(), phone=data.phone.strip(), segment=data.segment if data.segment in SEGMENTS else "walk-in")
    db.add(c)
    db.commit()
    return {"id": c.id, "name": c.name, "phone": c.phone, "segment": c.segment}


# ================================================================ counter orders
class ItemIn(BaseModel):
    product_id: int
    quantity: Decimal = Field(gt=0)
    discount_kobo: int = Field(0, ge=0)
    animal_id: int | None = None  # the tag of a cow or goat being sold


class PaymentIn(BaseModel):
    method: str
    amount_kobo: int
    reference: str = ""


class OrderIn(BaseModel):
    uuid: str | None = None
    customer_id: int | None = None
    items: list[ItemIn]
    payments: list[PaymentIn]
    note: str = ""
    standing_order_id: int | None = None


class VoidIn(BaseModel):
    reason: str
    approver_username: str | None = None
    approver_pin: str | None = None


def _dump(items: list[BaseModel]) -> list[dict]:
    return [i.model_dump() for i in items]


@router.post("/orders")
def create_order(data: OrderIn, response: Response, user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    payload = {"uuid": data.uuid, "customer_id": data.customer_id, "items": _dump(data.items), "payments": _dump(data.payments), "note": data.note,
               "standing_order_id": data.standing_order_id}
    order, created = orders_svc.create_counter_order(db, user, payload)
    if not created:
        response.status_code = 200
    return order_out(order, is_manager(user))


@router.get("/orders")
def list_orders(day: date | None = None, user: User = Depends(current_user), db: Session = Depends(get_db)) -> list[dict]:
    day = day or clock.local_today()
    start, end = clock.day_bounds_utc(day)
    q = select(Order).where(Order.created_at >= start, Order.created_at < end).order_by(Order.created_at.desc())
    if not is_manager(user):
        # cashiers see only their own sales, and only for today
        if day != clock.local_today():
            raise BusinessError("Cashiers can only see today's orders.", 403)
        q = q.where(Order.cashier_id == user.id)
    return [order_out(o, is_manager(user)) for o in db.scalars(q)]


def _order_for(db: Session, user: User, order_id: int) -> Order:
    order = db.get(Order, order_id) or _missing("Order")
    if not is_manager(user) and order.cashier_id != user.id:
        raise BusinessError("You can only open your own orders.", 403)
    return order


@router.get("/orders/{order_id}")
def get_order(order_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    return order_out(_order_for(db, user, order_id), is_manager(user))


@router.post("/orders/{order_id}/void")
def void_order(order_id: int, data: VoidIn, user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    order = _order_for(db, user, order_id)
    approver = orders_svc.check_approver(db, data.approver_username, data.approver_pin)
    orders_svc.void_order(db, order, user, data.reason, approver)
    db.commit()
    return order_out(order, is_manager(user))


# ================================================================ pre-orders (there is no cancel endpoint, on purpose)
class PreItemIn(BaseModel):
    product_id: int
    quantity: Decimal = Field(gt=0)
    agreed_unit_price_kobo: int | None = Field(None, gt=0)  # per sale unit; leave empty for "price on the day"


class DepositIn(BaseModel):
    amount_kobo: int
    method: str
    reference: str = ""


class PreorderIn(BaseModel):
    customer_id: int | None = None
    customer_name: str | None = None
    customer_phone: str | None = None
    pickup_at: datetime
    items: list[PreItemIn]
    deposit: DepositIn
    note: str = ""


class CollectItemIn(BaseModel):
    item_id: int
    quantity: Decimal = Field(gt=0)


class CollectIn(BaseModel):
    items: list[CollectItemIn] = []
    payments: list[PaymentIn] = []
    waive_late_fee: bool = False
    waive_reason: str = ""


def _pre(db: Session, pre_id: int) -> Preorder:
    return db.get(Preorder, pre_id) or _missing("Pre-order")


@router.post("/preorders")
def create_preorder(data: PreorderIn, user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    payload = data.model_dump()
    payload["pickup_at"] = data.pickup_at.replace(tzinfo=None)  # local wall-clock time from the form
    pre = pre_svc.create_preorder(db, user, payload)
    return preorder_out(db, pre)


@router.get("/preorders")
def list_preorders(status: str = "open", user: User = Depends(current_user), db: Session = Depends(get_db)) -> list[dict]:
    q = select(Preorder).order_by(Preorder.pickup_at)
    if status in ("open", "collected", "cancelled"):
        q = q.where(Preorder.status == status)
    if status == "collected":
        q = q.order_by(None).order_by(Preorder.collected_at.desc()).limit(100)
    if status == "cancelled":
        q = q.order_by(None).order_by(Preorder.id.desc()).limit(100)
    now = clock.utcnow()
    return [preorder_out(db, p, now) for p in db.scalars(q)]


@router.get("/preorders/{pre_id}")
def get_preorder(pre_id: int, user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    return preorder_out(db, _pre(db, pre_id))


@router.post("/preorders/{pre_id}/deposits")
def add_deposit(pre_id: int, data: DepositIn, user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    pre = _pre(db, pre_id)
    pre_svc.add_deposit(db, user, pre, data.amount_kobo, data.method, data.reference)
    db.refresh(pre)
    return preorder_out(db, pre)


class CancelIn(BaseModel):
    reason: str
    refund_method: str = "cash"


@router.post("/preorders/{pre_id}/cancel")
def cancel_preorder(pre_id: int, data: CancelIn, user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    """Manager or owner. The cancellation fee stays with the farm; the rest of the deposit is refunded."""
    pre = _pre(db, pre_id)
    result = pre_svc.cancel_preorder(db, user, pre, data.reason, data.refund_method)
    db.refresh(pre)
    return {**result, "preorder": preorder_out(db, pre)}


@router.post("/preorders/{pre_id}/quote")
def quote_pickup(pre_id: int, data: CollectIn, user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    pre = _pre(db, pre_id)
    if pre.status != "open":
        raise BusinessError("This pre-order has already been collected.")
    q = pre_svc.quote_pickup(db, pre, {i.item_id: i.quantity for i in data.items}, clock.utcnow())
    fee = 0 if data.waive_late_fee and is_manager(user) else q["late"]["fee_kobo"]
    total = q["subtotal_kobo"] + fee
    return {
        "lines": [
            {"item_id": item.id, "product_name": item.product_name, "unit": item.sale_unit, "quantity": line.qty_milli / 1000,
             "unit_price_kobo": line.unit_price_kobo, "line_total_kobo": line.total_kobo}
            for item, line in q["lines"]
        ],
        "subtotal_kobo": q["subtotal_kobo"],
        "late_days": q["late"]["late_days"],
        "late_fee_kobo": q["late"]["fee_kobo"],
        "late_fee_charged_kobo": fee,
        "total_kobo": total,
        "deposit_held_kobo": q["deposit_held_kobo"],
        "balance_kobo": total - q["deposit_held_kobo"],
    }


@router.post("/preorders/{pre_id}/collect")
def collect_preorder(pre_id: int, data: CollectIn, user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    pre = _pre(db, pre_id)
    order = pre_svc.collect_preorder(db, user, pre, data.model_dump())
    return order_out(order, is_manager(user))


# ================================================================ shifts
class CloseShiftIn(BaseModel):
    counted_cash_kobo: int = Field(ge=0)
    note: str = ""


@router.get("/shifts/current")
def current_shift(user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    shift = orders_svc.ensure_shift(db, user)
    db.commit()
    return shift_out(db, shift)


@router.post("/shifts/close")
def close_shift(data: CloseShiftIn, user: User = Depends(current_user), db: Session = Depends(get_db)) -> dict:
    shift = orders_svc.open_shift_for(db, user)
    if shift is None:
        raise BusinessError("You have no open shift.")
    orders_svc.close_shift(db, shift, data.counted_cash_kobo, data.note)
    db.commit()
    return shift_out(db, shift)


@router.get("/shifts")
def list_shifts(limit: int = 30, user: User = Depends(require_manager), db: Session = Depends(get_db)) -> list[dict]:
    return [shift_out(db, s) for s in db.scalars(select(Shift).order_by(Shift.opened_at.desc()).limit(min(limit, 200)))]


# ================================================================ reports (manager and owner)
def _range(from_: date | None, to: date | None, default_days: int = 30) -> tuple[date, date]:
    to = to or clock.local_today()
    from_ = from_ or date.fromordinal(to.toordinal() - default_days + 1)
    return from_, to


@router.get("/reports/overview")
def r_overview(from_: date | None = Query(None, alias="from"), to: date | None = None, user: User = Depends(require_manager), db: Session = Depends(get_db)) -> dict:
    return reports.overview(db, *_range(from_, to))


@router.get("/reports/products")
def r_products(from_: date | None = Query(None, alias="from"), to: date | None = None, user: User = Depends(require_manager), db: Session = Depends(get_db)) -> dict:
    return reports.products(db, *_range(from_, to))


@router.get("/reports/timeseries")
def r_timeseries(granularity: str = "day", from_: date | None = Query(None, alias="from"), to: date | None = None, user: User = Depends(require_manager), db: Session = Depends(get_db)) -> dict:
    if granularity not in ("day", "week", "month"):
        raise BusinessError("granularity must be day, week or month.")
    return reports.timeseries(db, *_range(from_, to, 30 if granularity == "day" else 180), granularity)


@router.get("/reports/months")
def r_months(user: User = Depends(require_manager), db: Session = Depends(get_db)) -> dict:
    return reports.months(db)


@router.get("/reports/patterns")
def r_patterns(from_: date | None = Query(None, alias="from"), to: date | None = None, user: User = Depends(require_manager), db: Session = Depends(get_db)) -> dict:
    return reports.patterns(db, *_range(from_, to, 90))


@router.get("/reports/daily-close")
def r_daily(day: date | None = None, user: User = Depends(require_manager), db: Session = Depends(get_db)) -> dict:
    return reports.daily_close(db, day or clock.local_today())


@router.get("/alerts")
def r_alerts(all: bool = False, user: User = Depends(require_manager), db: Session = Depends(get_db)) -> list[dict]:
    return reports.alerts(db, unread_only=not all)


@router.post("/alerts/read")
def read_alerts(user: User = Depends(require_manager), db: Session = Depends(get_db)) -> dict:
    now = clock.utcnow()
    for a in db.scalars(select(Alert).where(Alert.read_at.is_(None))):
        a.read_at = now
    db.commit()
    return {"ok": True}


# ================================================================ staff, settings, backup, export
class UserIn(BaseModel):
    username: str = Field(min_length=3, max_length=40, pattern=r"^[A-Za-z0-9._-]+$")
    full_name: str = Field(min_length=2, max_length=80)
    role: str
    pin: str | None = None              # leave empty: FarmCo makes a one-time code
    must_change: bool = True


class UserPatch(BaseModel):
    full_name: str | None = None
    role: str | None = None
    active: bool | None = None
    reset_pin: bool = False             # make a new one-time code for this person
    pin: str | None = None


@router.get("/users")
def list_users(user: User = Depends(require_owner), db: Session = Depends(get_db)) -> list[dict]:
    return [user_out(u) for u in db.scalars(select(User).order_by(User.full_name))]


@router.post("/users")
def add_user(data: UserIn, request: Request, user: User = Depends(require_owner), db: Session = Depends(get_db)) -> dict:
    """The owner never has to know a staff member's real PIN: the new person gets a one-time code and must choose their own at first sign-in."""
    if data.role not in ROLES:
        raise BusinessError(f"Role must be one of: {', '.join(ROLES)}.")
    if db.scalar(select(User).where(User.username == data.username.lower())):
        raise BusinessError("That username is taken.")
    temp = None
    if data.pin is None:
        temp = security.temporary_pin()
        pin, must = temp, True
    else:
        pin, must = data.pin, data.must_change
        if not must:
            security.check_credential(pin, data.role, data.username, data.full_name)
        else:
            temp = pin
    u = User(username=data.username.lower(), full_name=data.full_name.strip(), role=data.role, pin_hash=hash_pin(pin), must_change=must)
    db.add(u)
    security.log_event(db, "user_created", u.username, security.client_ip(request), actor_id=user.id, detail=f"role {u.role}")
    db.commit()
    return {**user_out(u), "temporary_pin": temp if must else None}


@router.patch("/users/{user_id}")
def patch_user(user_id: int, data: UserPatch, request: Request, user: User = Depends(require_owner), db: Session = Depends(get_db)) -> dict:
    target = db.get(User, user_id) or _missing("User")
    owners = db.scalar(select(func.count(User.id)).where(User.role == "owner", User.active.is_(True)))
    losing_owner = target.role == "owner" and ((data.active is False) or (data.role and data.role != "owner"))
    if losing_owner and owners <= 1:
        raise BusinessError("FarmCo must always have at least one active owner.")
    if target.id == user.id and (data.active is False or (data.role and data.role != user.role)):
        raise BusinessError("You cannot switch off or change the role of your own account.")
    ip, temp, revoke = security.client_ip(request), None, False
    if data.full_name:
        target.full_name = data.full_name.strip()
    if data.role and data.role != target.role:
        if data.role not in ROLES:
            raise BusinessError(f"Role must be one of: {', '.join(ROLES)}.")
        security.log_event(db, "role_changed", target.username, ip, actor_id=user.id, detail=f"{target.role} to {data.role}")
        target.role, revoke = data.role, True
    if data.active is not None and data.active != target.active:
        target.active, revoke = data.active, True
        security.log_event(db, "account_on" if data.active else "account_off", target.username, ip, actor_id=user.id)
    if data.reset_pin or data.pin:
        temp = data.pin or security.temporary_pin()
        target.pin_hash, target.must_change = hash_pin(temp), True
        security.clear_lock(db, target.username)
        security.log_event(db, "pin_reset", target.username, ip, actor_id=user.id, detail="one-time code given")
        revoke = True
    if revoke and target.id != user.id:
        security.revoke_sessions(db, target.id)
    db.commit()
    return {**user_out(target), "temporary_pin": temp}


@router.get("/security/events")
def security_events(user: User = Depends(require_owner), db: Session = Depends(get_db)) -> list[dict]:
    """Who signed in, who failed, who made or changed an account: the owner's record of access to FarmCo."""
    names = {u.id: u.full_name for u in db.scalars(select(User))}
    rows = db.scalars(select(SecurityEvent).where(SecurityEvent.kind != "login_fail_cleared").order_by(SecurityEvent.id.desc()).limit(150))
    return [{"at": clock.to_local(e.at).isoformat(timespec="minutes"), "kind": e.kind, "username": e.username, "ip": e.ip, "by": names.get(e.actor_id, ""), "detail": e.detail} for e in rows]


class SettingsIn(BaseModel):
    values: dict[str, str]


@router.get("/settings")
def get_settings(user: User = Depends(require_manager), db: Session = Depends(get_db)) -> dict:
    return {k: pricing.get_setting(db, k) for k in DEFAULT_SETTINGS}


@router.put("/settings")
def put_settings(data: SettingsIn, user: User = Depends(require_owner), db: Session = Depends(get_db)) -> dict:
    for key, value in data.values.items():
        if key in ("split_rules", "dept_percent"):
            raise BusinessError("Change how costs are shared on the Costs screen.")
        if key in ("margin_low_pct", "margin_high_pct", "preorder_cancel_fee_pct"):
            if not value.isdigit() or int(value) > (100 if key == "preorder_cancel_fee_pct" else 1000):
                raise BusinessError(f"{key} must be a whole number of percent.")
        if key == "backup_copy_folder" and value.strip():
            from pathlib import Path

            folder = Path(value.strip()).expanduser()
            if not folder.is_dir():
                raise BusinessError("That folder does not exist on this computer. Plug in the USB drive, or create the folder, then try again.")
            try:
                probe = folder / ".farmco-write-test"
                probe.write_text("ok")
                probe.unlink()
            except OSError:
                raise BusinessError("FarmCo cannot write to that folder. Choose another one.")
        if key in ("preorder_hold_hours", "late_fee_bp", "large_price_change_pct", "slow_mover_days", "credit_due_days", "supplier_due_days"):
            if not value.isdigit() or int(value) < 0:
                raise BusinessError(f"{key} must be a whole number, zero or more.")
        pricing.set_setting(db, key, value.strip())
    low, high = int(pricing.get_setting(db, "margin_low_pct")), int(pricing.get_setting(db, "margin_high_pct"))
    if low >= high:
        raise BusinessError("The 'too low' margin must be smaller than the 'too high' margin.")
    db.commit()
    return {k: pricing.get_setting(db, k) for k in DEFAULT_SETTINGS}


@router.post("/admin/backup")
def make_backup(request: Request, user: User = Depends(require_manager)) -> dict:
    path = backup.backup_now(request.app.state.engine, request.app.state.backup_dir)
    return {"file": path.name, **backup.copy_out(request.app.state.engine, path)}


@router.get("/admin/backup.db")
def download_backup(request: Request, user: User = Depends(require_owner)):
    """A fresh, complete copy of the farm's records to save anywhere. Owner only: it holds every account."""
    from fastapi.responses import FileResponse

    path = backup.backup_now(request.app.state.engine, request.app.state.backup_dir)
    return FileResponse(path, media_type="application/octet-stream", filename=path.name)


@router.get("/admin/backups")
def get_backups(request: Request, user: User = Depends(require_manager)) -> list[dict]:
    return backup.list_backups(request.app.state.backup_dir)


@router.get("/reports/monthly.pdf")
def monthly_pdf(month: str | None = None, user: User = Depends(require_manager), db: Session = Depends(get_db)) -> Response:
    """The month-end report. Without a month it covers the last full month (or this one, if it is the first of the month's first week)."""
    import re

    try:
        from . import monthly
    except ImportError:
        raise BusinessError("The report tool is not installed yet. Close FarmCo and start it again with start.bat (or start.sh); it installs it the first time.")

    if month is None:
        t = clock.local_today()
        month = f"{t.year - 1}-12" if t.month == 1 else f"{t.year}-{t.month - 1:02d}"
    if not re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", month):
        raise BusinessError("Month must look like 2026-11.")
    data = monthly.build(db, month)
    return Response(data, media_type="application/pdf", headers={"Content-Disposition": f'inline; filename="farmco-{month}.pdf"'})


@router.get("/admin/export.xlsx")
def export_xlsx(user: User = Depends(require_manager), db: Session = Depends(get_db)) -> Response:
    data = backup.export_workbook(db)
    name = f"farmco-export-{clock.local_today():%Y%m%d}.xlsx"
    return Response(data, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": f'attachment; filename="{name}"'})


# ================================================================ receipts
receipt_router = APIRouter()


@receipt_router.get("/receipt/order/{order_id}", response_class=HTMLResponse)
def order_receipt(order_id: int, print: int = 0, user: User = Depends(current_user), db: Session = Depends(get_db)) -> str:
    return receipts.order_receipt(db, _order_for(db, user, order_id), bool(print))


@receipt_router.get("/receipt/preorder/{pre_id}", response_class=HTMLResponse)
def preorder_receipt(pre_id: int, print: int = 0, user: User = Depends(current_user), db: Session = Depends(get_db)) -> str:
    return receipts.preorder_receipt(db, _pre(db, pre_id), bool(print))
