"""Group orders: the host's side under /api/group, and what a friend with the link can do under /api/groups/{link}."""

from typing import Annotated

from fastapi import APIRouter, Path, Request
from fastapi.responses import JSONResponse
from pydantic import Field

from app.api.accounts import Allergens, Budget, CurrentUser, Database, Diet, Payload, check_origin, limit, set_secret
from app.api.commerce import Quantity
from app.services import group

COOKIE = "twiggy_friend"
_STATUS = {"NOT_FOUND": 404, "INVALID_INPUT": 422, "QUANTITY_LIMIT": 422}

router = APIRouter(prefix="/api", tags=["group orders"])
Link = Annotated[str, Path(pattern=r"^[A-Za-z0-9_-]{22}$")]
DishId = Annotated[str, Path(pattern=r"^[A-Za-z0-9]{1,20}$")]


class Start(Payload):
    limit_each: Budget
    name: str | None = Field(default=None, max_length=100)


class Me(Payload):
    name: str = Field(max_length=100)
    diet: Diet
    allergens: Allergens = Field(default_factory=list)


def _answer(result: dict):
    if "error" in result:
        return JSONResponse(result, status_code=_STATUS.get(result["error"]["code"], 409))
    return result


@router.get("/group")
def mine(db: Database, uid: CurrentUser):
    return _answer(group.mine(db, uid))


@router.post("/group", dependencies=[limit("group", 20)])
def start(body: Start, db: Database, uid: CurrentUser):
    return _answer(group.start(db, uid, body.name, body.limit_each))


@router.post("/group/open")
def reopen(db: Database, uid: CurrentUser):
    return _answer(group.reopen(db, uid))


@router.delete("/group/friends/{friend_id}")
def remove(friend_id: Annotated[int, Path(ge=1, lt=2**31)], db: Database, uid: CurrentUser):
    return _answer(group.remove(db, uid, friend_id))


@router.get("/groups/{link}")
def look(link: Link, request: Request, db: Database):
    return _answer(group.look(db, link, request.cookies.get(COOKIE)))


@router.get("/groups/{link}/menu")
def menu(link: Link, request: Request, db: Database):
    return _answer(group.menu(db, link, request.cookies.get(COOKIE)))


# A whole office can sit behind one address, so these limits are for that address and not for one friend.

@router.post("/groups/{link}/me", dependencies=[limit("join", 40)])
def join(link: Link, body: Me, request: Request, db: Database):
    check_origin(request, required=True)
    result, secret = group.join(db, link, request.cookies.get(COOKIE), **body.model_dump())
    answer = JSONResponse(result, status_code=_STATUS.get(result["error"]["code"], 409) if "error" in result else 200)
    if secret:
        # Only this link's own addresses get it back, so one browser can be in several groups.
        set_secret(request, answer, COOKIE, secret, group.LINK_LIVES, path=f"/api/groups/{link}")
    return answer


@router.put("/groups/{link}/dishes/{dish_id}", dependencies=[limit("pick", 300)])
def choose(link: Link, dish_id: DishId, body: Quantity, request: Request, db: Database):
    check_origin(request, required=True)
    return _answer(group.choose(db, link, request.cookies.get(COOKIE), dish_id, body.quantity))
