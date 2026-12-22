import asyncio
import json

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select

from app.agent import policy, store
from app.agent.loop import Genie
from app.api.accounts import CurrentUser, Database
from app.models import Order
from app.services.cart import view_cart
from app.services.orders import track_order

router = APIRouter(prefix="/api")


class ChatRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    chat_id: str | None = Field(None, min_length=1, max_length=64)
    message: str = Field(min_length=1, max_length=4000)


def _stream(genie: Genie):
    for event in genie.stream():
        payload = {"chat_id": genie.turn.chat_id, **event["data"]}
        yield f"event: {event['event']}\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n"


class ChatResponse(StreamingResponse):
    def __init__(self, genie: Genie):
        self.genie = genie
        super().__init__(
            _stream(genie), media_type="text/event-stream",
            headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
        )

    async def __call__(self, scope, receive, send):
        try:
            await super().__call__(scope, receive, send)
        finally:
            # The request owns cleanup, even when streaming stopped between events.
            if not self.genie.finished:
                await asyncio.shield(asyncio.to_thread(self.genie.finish))


@router.post("/chat")
def chat(body: ChatRequest, request: Request, uid: CurrentUser):
    state = request.app.state
    try:
        turn = store.begin_turn(
            state.sessions, uid, body.chat_id, policy.clean(body.message),
            state.settings.chat_messages_per_minute,
        )
    except store.ChatError as exc:
        raise HTTPException(exc.status, str(exc)) from None
    genie = Genie(state.sessions, state.model, state.settings, turn, state.rules)
    return ChatResponse(genie)


@router.get("/chat/{chat_id}")
def read_chat(chat_id: str, uid: CurrentUser, db: Database):
    try:
        return {"chat_id": chat_id, "messages": store.history(db, uid, chat_id)}
    except store.ChatError as exc:
        raise HTTPException(exc.status, str(exc)) from None


@router.get("/cart")
def cart(uid: CurrentUser, db: Database):
    return view_cart(db, uid)


@router.get("/orders")
def orders(uid: CurrentUser, db: Database):
    ids = db.scalars(select(Order.id).where(Order.user_id == uid).order_by(Order.placed_at.desc()))
    return {"orders": [track_order(db, uid, oid) for oid in ids]}


@router.get("/orders/{order_id}")
def order(order_id: str, uid: CurrentUser, db: Database):
    result = track_order(db, uid, order_id)
    if "error" in result:
        raise HTTPException(404, "Order not found.")
    return result
