"""Nightly backup and Excel export. The owner keeps control of the data."""
from __future__ import annotations

import io
import sqlite3
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Font
from sqlalchemy import select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from . import clock
from .errors import BusinessError
from .models import Deposit, Order, Preorder, Price, User

KEEP = 30


def sqlite_path(engine: Engine) -> Path | None:
    if engine.dialect.name != "sqlite":
        return None
    db = engine.url.database
    return Path(db) if db and db != ":memory:" else None


def backup_now(engine: Engine, backup_dir: Path) -> Path:
    src_path = sqlite_path(engine)
    if src_path is None:
        raise BusinessError("Automatic backup supports the default SQLite database. For PostgreSQL, schedule pg_dump.", 501)
    backup_dir.mkdir(parents=True, exist_ok=True)
    target = backup_dir / f"farmco-{clock.to_local(clock.utcnow()):%Y%m%d-%H%M%S}.db"
    src = sqlite3.connect(src_path)
    dst = sqlite3.connect(target)
    try:
        src.backup(dst)  # consistent copy, safe while the app is running
    finally:
        dst.close()
        src.close()
    for old in sorted(backup_dir.glob("farmco-*.db"))[:-KEEP]:
        old.unlink(missing_ok=True)
    return target


def copy_out(engine: Engine, target: Path) -> dict:
    """Also copy a fresh backup to the folder the owner chose (a USB drive, or a folder a cloud app such as OneDrive or Dropbox keeps in sync).
    Never raises: a missing USB stick must not stop the shop. The answer says what happened."""
    import shutil

    from sqlalchemy import text

    try:
        with engine.connect() as c:
            row = c.execute(text("SELECT value FROM settings WHERE key = 'backup_copy_folder'")).first()
        folder = (row[0] if row else "").strip()
        if not folder:
            return {"copied_to": None, "copy_error": None}
        dest = Path(folder).expanduser()
        if not dest.is_dir():
            return {"copied_to": None, "copy_error": f"The folder {folder} was not found. Is the USB drive plugged in?"}
        shutil.copy2(target, dest / target.name)
        old = sorted(dest.glob("farmco-*.db"))[:-KEEP]
        for f in old:
            f.unlink(missing_ok=True)
        return {"copied_to": str(dest / target.name), "copy_error": None}
    except Exception as exc:
        return {"copied_to": None, "copy_error": f"Could not copy the backup: {exc}"}


def list_backups(backup_dir: Path) -> list[dict]:
    files = sorted(backup_dir.glob("farmco-*.db"), reverse=True) if backup_dir.exists() else []
    out = []
    for f in files:
        modified = datetime.fromtimestamp(f.stat().st_mtime, tz=timezone.utc).replace(tzinfo=None)
        out.append({"name": f.name, "size_kb": round(f.stat().st_size / 1024), "modified": clock.to_local(modified).strftime("%Y-%m-%d %H:%M")})
    return out


def start_scheduler(engine: Engine, backup_dir: Path, hhmm: str = "23:30") -> threading.Thread:
    """Checks once a minute; makes one backup per local day at or after hh:mm."""
    hour, minute = (int(x) for x in hhmm.split(":"))

    def loop() -> None:
        while True:
            try:
                now = clock.to_local(clock.utcnow())
                today = f"{now:%Y%m%d}"
                done = any(backup_dir.glob(f"farmco-{today}-*.db")) if backup_dir.exists() else False
                if not done and (now.hour, now.minute) >= (hour, minute):
                    copy_out(engine, backup_now(engine, backup_dir))
            except Exception:  # never crash the shop app because a backup failed; the owner sees it missing in the list
                pass
            time.sleep(60)

    t = threading.Thread(target=loop, name="farmco-backup", daemon=True)
    t.start()
    return t


def export_workbook(db: Session) -> bytes:
    from .views import local_iso

    wb = Workbook()

    def sheet(title: str, header: list[str], rows: list[list]) -> None:
        ws = wb.create_sheet(title)
        ws.append(header)
        for c in ws[1]:
            c.font = Font(bold=True)
        for r in rows:
            ws.append(r)
        ws.freeze_panes = "A2"
        for i, h in enumerate(header, 1):
            ws.column_dimensions[ws.cell(row=1, column=i).column_letter].width = max(14, len(h) + 2)

    wb.remove(wb.active)
    n = lambda kobo: None if kobo is None else kobo / 100
    orders = list(db.scalars(select(Order).order_by(Order.created_at)))
    sheet("Orders", ["Number", "Date and time", "Cashier", "Customer", "Phone", "Channel", "Status", "Items total (N)", "Late fee (N)", "Total (N)", "Paid by"],
          [[o.number, local_iso(o.created_at), o.cashier.full_name, o.customer.name if o.customer else "", o.customer.phone if o.customer else "",
            o.channel, o.status, n(o.subtotal_kobo), n(o.late_fee_kobo), n(o.total_kobo),
            ", ".join(f"{p.method} {p.amount_kobo/100:,.2f}" for p in o.payments)] for o in orders])
    sheet("Order items", ["Order", "Date and time", "Status", "Product", "Family", "Quantity", "Unit", "Price per unit (N)", "Cost per unit (N)", "Discount (N)", "Line total (N)"],
          [[o.number, local_iso(o.created_at), o.status, i.product_name, i.family, i.quantity_milli / 1000, i.sale_unit,
            n(i.unit_price_kobo), n(i.unit_cost_kobo), n(i.discount_kobo), n(i.line_total_kobo)] for o in orders for i in o.items])
    pres = list(db.scalars(select(Preorder).order_by(Preorder.created_at)))
    sheet("Pre-orders", ["Number", "Created", "Customer", "Phone", "Pickup time", "Status", "Estimated total (N)", "Collected", "Order"],
          [[p.number, local_iso(p.created_at), p.customer.name, p.customer.phone, local_iso(p.pickup_at), p.status,
            n(p.estimated_total_kobo), local_iso(p.collected_at), p.order_id] for p in pres])
    sheet("Deposits", ["Pre-order", "Paid at", "Method", "Amount (N)", "Status"],
          [[d.preorder.number, local_iso(d.paid_at), d.method, n(d.amount_kobo), d.status] for d in db.scalars(select(Deposit).order_by(Deposit.paid_at))])
    users = {u.id: u.full_name for u in db.scalars(select(User))}
    sheet("Price changes", ["Date and time", "Product", "Old price per unit (N)", "New price per unit (N)", "Changed by", "Large change"],
          [[local_iso(p.effective_from), p.product.name, n(p.prev_price_kobo), n(p.price_kobo), users.get(p.set_by, ""), "yes" if p.large_change else ""]
           for p in db.scalars(select(Price).order_by(Price.effective_from))])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()
