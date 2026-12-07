"""Advisor routes (owner only: staff activity is in the data)."""
from __future__ import annotations

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from . import advisor, advisor_tools, digest
from .errors import BusinessError
from .models import AdvisorChat, AdvisorMessage, User
from .security import get_db, require_owner
from .views import local_iso

router = APIRouter(prefix="/api/advisor")


class KeyIn(BaseModel):
    key: str = Field(max_length=300)


class ChatIn(BaseModel):
    message: str = Field(max_length=1000)
    chat_id: int | None = None


@router.get("/status")
def status(user: User = Depends(require_owner), db: Session = Depends(get_db)) -> dict:
    key = advisor.get_key(db)
    return {"key_set": bool(key), "key_hint": f"…{key[-4:]}" if key else "", "model": advisor.get_setting(db, "advisor_groq_model")}


@router.put("/key")
def put_key(data: KeyIn, user: User = Depends(require_owner), db: Session = Depends(get_db)) -> dict:
    advisor.set_key(db, data.key)
    db.commit()
    return status(user, db)


@router.get("/findings")
def get_findings(days: int = 30, user: User = Depends(require_owner), db: Session = Depends(get_db)) -> dict:
    dg = digest.build(db, max(7, min(days, 120)))
    return {"period": dg["period"], "findings": digest.findings(dg)}


@router.post("/chat")
def post_chat(data: ChatIn, user: User = Depends(require_owner), db: Session = Depends(get_db)) -> dict:
    out = advisor.chat(db, user, data.chat_id, data.message)
    db.commit()
    return out


@router.get("/chats")
def chats(user: User = Depends(require_owner), db: Session = Depends(get_db)) -> list[dict]:
    return [{"id": c.id, "title": c.title, "updated_at": local_iso(c.updated_at)} for c in db.scalars(select(AdvisorChat).where(AdvisorChat.user_id == user.id).order_by(AdvisorChat.updated_at.desc()).limit(30))]


@router.get("/chats/{chat_id}")
def get_chat(chat_id: int, user: User = Depends(require_owner), db: Session = Depends(get_db)) -> dict:
    c = db.get(AdvisorChat, chat_id)
    if c is None or c.user_id != user.id:
        raise BusinessError("That chat was not found.", 404)
    return {"id": c.id, "title": c.title, "messages": [advisor.message_out(m) for m in db.scalars(select(AdvisorMessage).where(AdvisorMessage.chat_id == c.id).order_by(AdvisorMessage.id))]}


@router.delete("/chats/{chat_id}")
def delete_chat(chat_id: int, user: User = Depends(require_owner), db: Session = Depends(get_db)) -> dict:
    c = db.get(AdvisorChat, chat_id)
    if c is None or c.user_id != user.id:
        raise BusinessError("That chat was not found.", 404)
    for m in db.scalars(select(AdvisorMessage).where(AdvisorMessage.chat_id == c.id)):
        db.delete(m)
    db.flush()
    db.delete(c)
    db.commit()
    return {"ok": True}
