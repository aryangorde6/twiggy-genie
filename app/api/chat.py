import asyncio
import json

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field, field_validator

from app import auth
from app.agent import policy, store
from app.agent.loop import Genie
from app.api.accounts import Database, Id, Shopper, client_ip, limit
from app.rows import act_for

router = APIRouter(prefix="/api", tags=["chat"])


class ChatRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    chat_id: str | None = Field(None, min_length=1, max_length=64)
    message: str = Field(min_length=1, max_length=1000)

    @field_validator("chat_id", "message")
    @classmethod
    def without_nulls(cls, value: str | None) -> str | None:
        return value and value.replace("\x00", "")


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


@router.post("/chat", dependencies=[limit("chat-address", 200)])
def chat(body: ChatRequest, request: Request, uid: Shopper):
    if request.state.token_kind == "mcp":
        # A "yes" typed here orders. It has to come from the shopper's own browser, not from whoever holds a token.
        raise HTTPException(403, "Chat with Genie on the page. A personal token is for /mcp.")
    state = request.app.state
    try:
        turn = store.begin_turn(
            state.sessions, uid, body.chat_id, policy.clean(body.message),
            state.settings.chat_messages_per_minute, visitor=auth.token_hash(client_ip(request))[:16],
        )
    except store.ChatError as exc:
        raise HTTPException(exc.status, str(exc)) from None
    genie = Genie(state.sessions, state.model, state.settings, turn, state.rules)
    return ChatResponse(genie)


@router.get("/chat/{chat_id}")
def read_chat(chat_id: Id, uid: Shopper, db: Database):
    act_for(db, uid)
    try:
        return {"chat_id": chat_id, "messages": store.history(db, uid, chat_id)}
    except store.ChatError as exc:
        raise HTTPException(exc.status, str(exc)) from None
