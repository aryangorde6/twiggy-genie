"""Short transactions only. Never hold a database lock during model generation."""

from dataclasses import dataclass
from datetime import timedelta
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.orm import Session, sessionmaker

from app.auth import allow_request
from app.guardrails import IST
from app.models import Chat, DailyCalls, Message
from app.services import common


class ChatError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status


class DailyLimit(Exception):
    pass


@dataclass(frozen=True)
class Turn:
    user_id: int
    chat_id: str
    turn_id: str
    message: str
    history: list[dict]
    asked: bool
    previous_preview: str | None


def history(db: Session, uid: int, chat_id: str, limit: int | None = None) -> list[dict]:
    if db.get(Chat, (uid, chat_id)) is None:
        raise ChatError(404, "Chat not found.")
    query = select(Message).where(
        Message.user_id == uid, Message.chat_id == chat_id,
    ).order_by(Message.id.desc())
    return [
        {"role": row.role, "text": row.text, "details": row.details}
        for row in reversed(db.scalars(query.limit(limit)).all())
    ]


def begin_turn(sessions: sessionmaker, uid: int, chat_id: str | None,
               message: str, per_minute: int) -> Turn:
    with sessions.begin() as db:
        if not allow_request(db, str(uid), "chat", per_minute):
            raise ChatError(429, "Chat limit reached. Try again in a minute.")
        common.load_user(db, uid, lock=True)
        now = common.now()
        if chat_id is None:
            chat = Chat(user_id=uid, id=uuid4().hex)
            db.add(chat)
            db.flush()
        else:
            chat = db.get(Chat, (uid, chat_id))
            if not chat:
                raise ChatError(404, "Chat not found.")
        if chat.active_turn and chat.lease_until > now:
            raise ChatError(409, "This chat is still answering your previous message.")
        turn = Turn(uid, chat.id, uuid4().hex, message, history(db, uid, chat.id, 16),
                    chat.asked, chat.pending_id)
        # Every new user turn consumes the opportunity to approve the last preview.
        chat.pending_id = None
        chat.active_turn = turn.turn_id
        chat.lease_until = now + timedelta(seconds=90)
        db.add(Message(user_id=uid, chat_id=chat.id, role="user", text=message, created_at=now))
        return turn


def finish_turn(sessions: sessionmaker, turn: Turn, text: str, details: dict,
                pending: str | None, asked: bool) -> None:
    with sessions.begin() as db:
        common.load_user(db, turn.user_id, lock=True)
        chat = db.get(Chat, (turn.user_id, turn.chat_id))
        if not chat or chat.active_turn != turn.turn_id:
            return
        if not text.strip():
            order = details.get("order_status")
            text = (f"Order status is {order['status']}." if order else
                    "The reply was interrupted. Check your cart before continuing.")
        chat.active_turn = chat.lease_until = None
        chat.asked = asked
        chat.pending_id = pending
        db.add(Message(
            user_id=turn.user_id, chat_id=turn.chat_id, role="assistant",
            text=text, details=details, created_at=common.now(),
        ))


def reserve_call(sessions: sessionmaker, limit: int) -> None:
    """Count each provider attempt, including retries, across all instances."""
    if not limit:
        raise DailyLimit
    day = common.now().astimezone(IST).date().isoformat()
    with sessions.begin() as db:
        insert = sqlite_insert if db.get_bind().dialect.name == "sqlite" else pg_insert
        query = insert(DailyCalls).values(day=day, calls=1).on_conflict_do_update(
            index_elements=["day"], set_={"calls": DailyCalls.calls + 1},
            where=DailyCalls.calls < limit,
        ).returning(DailyCalls.calls)
        if db.scalar(query) is None:
            raise DailyLimit
