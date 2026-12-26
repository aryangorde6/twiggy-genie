"""Short transactions only. Never hold a database lock during model generation."""

from dataclasses import dataclass
from datetime import timedelta
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.orm import Session, sessionmaker

from app.agent import policy
from app.agent.preferences import exclusions, fine_again
from app.auth import allow_request
from app.guardrails import IST, KNOWN_ALLERGENS, words
from app.hindi import to_latin
from app.models import Chat, DailyCalls, Message
from app.rows import act_for
from app.services import common
from app.services.search import food_words


class ChatError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status


class DailyLimit(Exception):
    def __init__(self, *, personal: bool = False):
        super().__init__()
        self.personal = personal


@dataclass(frozen=True)
class Turn:
    user_id: int
    chat_id: str
    turn_id: str
    typed: str
    message: str  # The same words in Latin letters. Every rule reads this one.
    history: list[dict]
    asked: bool
    previous_preview: str | None
    exclusions: frozenset[str]
    visitor: str | None = None


def history(db: Session, uid: int, chat_id: str, limit: int = 200) -> list[dict]:
    if db.get(Chat, (uid, chat_id)) is None:
        raise ChatError(404, "Chat not found.")
    query = select(Message).where(
        Message.user_id == uid, Message.chat_id == chat_id,
    ).order_by(Message.id.desc())
    return [
        {"role": row.role, "text": row.text, "details": row.details}
        for row in reversed(db.scalars(query.limit(limit)).all())
    ]


# These can be checked for every dish, although no dish has them in its name.
_CHECKED = KNOWN_ALLERGENS | {"fish", "meat", "non-Jain food"}


def _left_out(db: Session, chat: Chat, diet: str, message: str) -> list[str]:
    """Carry "no paneer" and "I'm vegetarian" through the chat. Words the menu never uses can't be checked, so skip them."""
    foods = exclusions(message) - common.COVERED.get(diet, set())
    if foods - _CHECKED:
        menu = food_words(db)
        foods = {f for f in foods if f in _CHECKED or menu.intersection(words(f))}
    return sorted((set(chat.exclusions or ()) - fine_again(message)) | foods)


def begin_turn(sessions: sessionmaker, uid: int, chat_id: str | None,
               typed: str, per_minute: int, visitor: str | None = None) -> Turn:
    message = to_latin(typed)
    with sessions.begin() as db:
        if not allow_request(db, str(uid), "chat", per_minute):
            raise ChatError(429, "Chat limit reached. Try again in a minute.")
        act_for(db, uid)
        user = common.load_user(db, uid, lock=True)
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
        chat.exclusions = _left_out(db, chat, user.diet, message)
        turn = Turn(uid, chat.id, uuid4().hex, typed, message, history(db, uid, chat.id, 16),
                    chat.asked, chat.pending_id, frozenset(chat.exclusions), visitor)
        # Every new user turn consumes the opportunity to approve the last preview.
        chat.pending_id = None
        chat.active_turn = turn.turn_id
        chat.lease_until = now + timedelta(seconds=90)
        db.add(Message(user_id=uid, chat_id=chat.id, role="user", text=typed, created_at=now))
        return turn


def finish_turn(sessions: sessionmaker, turn: Turn, text: str, details: dict,
                pending: str | None, asked: bool, left_out: frozenset[str] | None = None) -> None:
    with sessions.begin() as db:
        act_for(db, turn.user_id)
        common.load_user(db, turn.user_id, lock=True)
        chat = db.get(Chat, (turn.user_id, turn.chat_id))
        if not chat or chat.active_turn != turn.turn_id:
            return
        if not text.strip():
            order = details.get("order_status")
            text = (policy.status_sentence(order, policy.hinglish(turn.typed)) if order else
                    "The reply was interrupted. Check your cart before continuing.")
        chat.active_turn = chat.lease_until = None
        chat.asked = asked
        chat.pending_id = pending
        if left_out is not None:
            chat.exclusions = sorted(left_out)
        db.add(Message(
            user_id=turn.user_id, chat_id=turn.chat_id, role="assistant",
            text=text, details=details, created_at=common.now(),
        ))


def reserve_call(sessions: sessionmaker, limit: int, *personal: tuple[str, int]) -> None:
    """Count each provider attempt, including retries, across all instances.

    Personal caps come first, so one visitor can never use up the shared one.
    """
    day = common.now().astimezone(IST).date().isoformat()
    caps = [*personal, ("all", limit)]
    with sessions.begin() as db:
        insert = sqlite_insert if db.get_bind().dialect.name == "sqlite" else pg_insert
        for scope, cap in caps:
            query = insert(DailyCalls).values(day=day, scope=scope, calls=1).on_conflict_do_update(
                index_elements=["day", "scope"], set_={"calls": DailyCalls.calls + 1},
                where=DailyCalls.calls < cap,
            ).returning(DailyCalls.calls)
            # Raising here also rolls back the counts before it.
            if not cap or db.scalar(query) is None:
                raise DailyLimit(personal=scope != "all")
