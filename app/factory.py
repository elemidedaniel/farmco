"""Application factory. Tests build an app on a temporary database; production uses app.main."""
from __future__ import annotations

import os
from pathlib import Path

from dotenv import load_dotenv
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from . import backup, clock
from .api import receipt_router, router
from .api2 import router as router2
from .api3 import router as router3
from .api4 import router as router4
from .db import ROOT, default_url, make_engine, make_sessionmaker, run_migrations
from .errors import BusinessError


def _backup_before_upgrade(url: str, backup_root: Path) -> None:
    """If an existing database is behind the latest schema, copy it aside first, so an upgrade can always be undone."""
    import shutil
    import sqlite3
    from alembic.config import Config
    from alembic.script import ScriptDirectory
    if not url.startswith("sqlite:///"):
        return
    path = Path(url[len("sqlite:///"):])
    if not path.exists() or path.stat().st_size == 0:
        return
    try:
        con = sqlite3.connect(path)
        row = con.execute("select version_num from alembic_version").fetchone()
        con.close()
    except sqlite3.Error:
        return
    cfg = Config()
    cfg.set_main_option("script_location", str(ROOT / "migrations"))
    head = ScriptDirectory.from_config(cfg).get_current_head()
    if row and row[0] != head:
        backup_root.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, backup_root / f"before-upgrade-{row[0]}-{clock.utcnow():%Y%m%d-%H%M%S}.db")


def create_app(database_url: str | None = None, backup_dir: Path | None = None, scheduler: bool | None = None) -> FastAPI:
    load_dotenv()
    url = database_url or default_url()
    backup_root = backup_dir or Path(os.getenv("FARMCO_BACKUP_DIR") or ROOT / "backups")
    _backup_before_upgrade(url, backup_root)
    run_migrations(url)  # the database is always brought up to date before the shop opens
    engine = make_engine(url)

    app = FastAPI(title="FarmCo", version="1.0.0")
    app.state.engine = engine
    app.state.SessionLocal = make_sessionmaker(engine)
    app.state.backup_dir = backup_root

    @app.exception_handler(BusinessError)
    async def business_error(_: Request, exc: BusinessError) -> JSONResponse:
        return JSONResponse({"detail": exc.message}, status_code=exc.status)

    @app.exception_handler(RequestValidationError)
    async def validation_error(_: Request, exc: RequestValidationError) -> JSONResponse:
        first = exc.errors()[0] if exc.errors() else {}
        where = ".".join(str(x) for x in first.get("loc", []) if x not in ("body", "query"))
        return JSONResponse({"detail": f"Check this field: {where or 'request'} ({first.get('msg', 'invalid')})."}, status_code=422)

    app.include_router(router)
    app.include_router(router4)   # batches and departments (before router2)
    app.include_router(router3)   # before router2 so /animals/lookup is not read as /animals/{id}
    app.include_router(router2)
    app.include_router(receipt_router)
    app.mount("/static", StaticFiles(directory=ROOT / "static"), name="static")

    @app.get("/", include_in_schema=False)
    def index() -> FileResponse:
        return FileResponse(ROOT / "static" / "index.html", headers={"Cache-Control": "no-store"})

    run_scheduler = scheduler if scheduler is not None else os.getenv("FARMCO_BACKUP_SCHEDULER", "1") == "1"
    if run_scheduler and backup.sqlite_path(engine):
        backup.start_scheduler(engine, app.state.backup_dir, os.getenv("FARMCO_BACKUP_TIME", "23:30"))
    return app
