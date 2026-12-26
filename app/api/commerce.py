"""The commerce API. Every route that changes something runs the same tool as /mcp, so the two can't disagree.

Sign in with the web cookie, or send the bearer token used for /mcp.
"""

import asyncio
import json
from time import monotonic
from typing import Annotated

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select

from app import auth
from app.api.accounts import Id, Shopper, may_search
from app.connect import yes_page
from app.models import Order
from app.rows import act_for
from app.services import orders as order_service
from app.services.common import error
from app.tools import Add, Cart, Menu, Placed, Preview, Refusal, Results, Search, call_tool
from app.tools import Order as OrderDetails

router = APIRouter(prefix="/api", tags=["commerce"], responses={
    401: {"description": "Sign in or send a valid bearer token."},
    404: {"model": Refusal}, 409: {"model": Refusal}, 422: {"model": Refusal},
})
_STATUS = {"RATE_LIMITED": 429, "NOT_FOUND": 404, "INVALID_INPUT": 422, "QUANTITY_LIMIT": 422, "INTERNAL_ERROR": 500}
FINAL = {"DELIVERED", "CANCELLED"}
# A tracking stream sleeps until the next stage and only looks for a cancellation in between.
CHECK_SECONDS = 10
# The browser reconnects by itself, so no request stays open for a whole delivery.
STREAM_SECONDS = 240
STREAMS_EACH = 10


def _run(request: Request, uid: int, tool: str, **arguments):
    result = call_tool(request.app.state.sessions, uid, tool, arguments, yes_page=yes_page(request))
    if "error" in result:
        return JSONResponse(result, status_code=_STATUS.get(result["error"]["code"], 409))
    return result


class Quantity(BaseModel):
    model_config = ConfigDict(extra="forbid")

    quantity: int = Field(ge=0, le=20, strict=True, description="0 removes the item.")


class Confirmation(BaseModel):
    model_config = ConfigDict(extra="forbid")

    confirmation_id: str = Field(min_length=1, max_length=100)


@router.get("/restaurants", response_model=Results)
def search(request: Request, uid: Shopper, filters: Annotated[Search, Query()]):
    if not may_search(request, uid):
        return JSONResponse(error("RATE_LIMITED"), 429, {"Retry-After": "60"})
    return _run(request, uid, "search_restaurants", **filters.model_dump(exclude_none=True))


@router.get("/restaurants/{restaurant_id}/menu", response_model=Menu)
def menu(restaurant_id: str, request: Request, uid: Shopper):
    return _run(request, uid, "get_menu", restaurant_id=restaurant_id)


@router.get("/cart", response_model=Cart)
def cart(request: Request, uid: Shopper):
    return _run(request, uid, "view_cart")


@router.post("/cart/items", response_model=Cart)
def add_item(body: Add, request: Request, uid: Shopper):
    return _run(request, uid, "add_to_cart", **body.model_dump())


@router.patch("/cart/items/{dish_id}", response_model=Cart)
def change_item(dish_id: str, body: Quantity, request: Request, uid: Shopper):
    return _run(request, uid, "update_cart_item", dish_id=dish_id, quantity=body.quantity)


@router.delete("/cart/items/{dish_id}", response_model=Cart)
def remove_item(dish_id: str, request: Request, uid: Shopper):
    return _run(request, uid, "update_cart_item", dish_id=dish_id, quantity=0)


@router.delete("/cart", response_model=Cart)
def clear(request: Request, uid: Shopper):
    return _run(request, uid, "clear_cart")


@router.post("/orders/preview", response_model=Preview)
def preview(request: Request, uid: Shopper):
    return _run(request, uid, "preview_order")


@router.get("/orders/preview/{confirmation_id}", response_model=Preview)
def bill(confirmation_id: Id, request: Request, uid: Shopper):
    with request.app.state.sessions() as db:
        act_for(db, uid)
        result = order_service.bill_behind(db, uid, confirmation_id)
    return JSONResponse(result, status_code=409) if "error" in result else result


@router.post("/orders", response_model=Placed)
def place(body: Confirmation, request: Request, uid: Shopper):
    return _run(request, uid, "place_order", confirmation_id=body.confirmation_id)


@router.get("/orders")
def orders(request: Request, uid: Shopper) -> dict[str, list[OrderDetails]]:
    with request.app.state.sessions() as db:
        act_for(db, uid)
        latest = select(Order.id).where(Order.user_id == uid).order_by(Order.placed_at.desc()).limit(50)
        return {"orders": [order_service.track_order(db, uid, oid) for oid in db.scalars(latest).all()]}


@router.get("/orders/{order_id}", response_model=OrderDetails)
def order(order_id: str, request: Request, uid: Shopper):
    return _run(request, uid, "track_order", order_id=order_id)


@router.post("/orders/{order_id}/cancel", response_model=OrderDetails)
def cancel(order_id: str, request: Request, uid: Shopper):
    return _run(request, uid, "cancel_order", order_id=order_id)


@router.get("/orders/{order_id}/events", response_class=StreamingResponse)
def follow(order_id: str, request: Request, uid: Shopper):
    """Server-sent events. Each connection starts with the current status, so none is missed."""
    sessions, following = request.app.state.sessions, request.app.state.following
    with sessions.begin() as db:
        if following[uid] >= STREAMS_EACH or not auth.allow_request(db, str(uid), "follow", 30):
            raise HTTPException(429, "Too many tracking requests. Try again in a minute.",
                                headers={"Retry-After": "60"})
    found = _run(request, uid, "track_order", order_id=order_id)
    if isinstance(found, JSONResponse):
        return found

    def look() -> tuple[dict, float | None]:
        with sessions() as db:
            act_for(db, uid)
            return (order_service.track_order(db, uid, order_id),
                    order_service.seconds_to_next_stage(db, uid, order_id))

    async def stream():
        deadline, sent = monotonic() + STREAM_SECONDS, None
        following[uid] += 1  # Counted here, where the end always comes too. All streams share one thread.
        try:
            yield "retry: 3000\n\n"
            while True:
                details, wait = await asyncio.to_thread(look)
                if (details["status"], details["minutes_left"]) != sent:
                    sent = details["status"], details["minutes_left"]
                    yield (f"id: {details['status']}\nevent: order_status\n"
                           f"data: {json.dumps(details, ensure_ascii=False)}\n\n")
                if details["status"] in FINAL or monotonic() >= deadline:
                    return
                await asyncio.sleep(max(0.05, min(CHECK_SECONDS, wait or CHECK_SECONDS)))
                yield ": still on its way\n\n"
        finally:
            following[uid] -= 1

    return StreamingResponse(stream(), media_type="text/event-stream", headers={
        "Cache-Control": "no-store", "X-Accel-Buffering": "no"})
