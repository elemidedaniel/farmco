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
from .api5 import router as router5
from .api6 import router as router6
from .api7 import router as router7
from .api8 import router as router8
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


def _announce_setup_code(app, url: str) -> None:
    """Until an owner exists, show a one-time setup code on this computer. Only someone who can see it can create the owner account."""
    from sqlalchemy import func, select

    from .api import setup_code_for
    from .models import User

    with app.state.SessionLocal() as db:
        if db.scalar(select(func.count(User.id))):
            return
    code = setup_code_for(app)
    if url.startswith("sqlite:///") and url != "sqlite:///:memory:" and "pytest" not in os.environ.get("_", "") and not os.getenv("PYTEST_CURRENT_TEST"):
        path = Path(url.replace("sqlite:///", "", 1)).parent / "setup-code.txt"
        try:
            path.write_text(f"FarmCo setup code: {code}\nType this on the setup page to create the owner. It stops working once the owner exists.\n")
            app.state.setup_code_file = path
        except OSError:
            pass
    print(f"\n  FarmCo first-time setup code:  {code}\n  (also saved in data/setup-code.txt). Type it on the setup page.\n", flush=True)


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
    _announce_setup_code(app, url)

    @app.middleware("http")
    async def safety(request: Request, call_next):
        """Refuse requests that another website made through the owner's browser, and tell the browser to be strict."""
        if request.method not in ("GET", "HEAD", "OPTIONS"):
            origin = request.headers.get("origin")
            if origin and origin.split("://", 1)[-1] != request.headers.get("host", ""):
                return JSONResponse({"detail": "This request came from another website and was refused."}, status_code=403)
        response = await call_next(request)
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("Referrer-Policy", "no-referrer")
        response.headers.setdefault("Content-Security-Policy", "default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; frame-ancestors 'none'; base-uri 'self'; form-action 'self'")
        if request.url.path.startswith("/api/"):
            response.headers.setdefault("Cache-Control", "no-store")
        return response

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
    app.include_router(router5)
    app.include_router(router6)
    app.include_router(router7)
    app.include_router(router8)
    app.include_router(receipt_router)
    class _Fresh(StaticFiles):
        """Always ask the server whether a script changed, so an upgrade is never run with old cached screens."""

        async def get_response(self, path, scope):
            resp = await super().get_response(path, scope)
            resp.headers["Cache-Control"] = "no-cache"
            return resp

    app.mount("/static", _Fresh(directory=ROOT / "static"), name="static")

    @app.get("/", include_in_schema=False)
    def index() -> FileResponse:
        return FileResponse(ROOT / "static" / "index.html", headers={"Cache-Control": "no-store"})

    run_scheduler = scheduler if scheduler is not None else os.getenv("FARMCO_BACKUP_SCHEDULER", "1") == "1"
    if run_scheduler and backup.sqlite_path(engine):
        backup.start_scheduler(engine, app.state.backup_dir, os.getenv("FARMCO_BACKUP_TIME", "23:30"))
    return app
