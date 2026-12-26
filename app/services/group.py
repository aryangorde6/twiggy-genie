"""Group orders. Friends open a link, say what they can't eat, and pick dishes for themselves.

A friend has no account and can't order. Their picks become lines of the host's cart, so the bill, the
yes and every money rule stay where they were. Each line is checked against the rules of the person who
picked it, and again when the order is placed.
"""

import secrets
import unicodedata
from datetime import timedelta

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.auth import token_hash
from app.guardrails import allergen_conflicts, unknown_allergens, untrusted_description
from app.models import Cart, Dish, GroupFriend, GroupItem, GroupOrder, Restaurant
from app.rows import act_for, hold
from app.services import common
from app.services.cart import live_group, read_cart, units, view_cart
from app.services.menu import dish_info
from app.services.orders import track_order

MAX_FRIENDS = 12
LINK_LIVES = timedelta(hours=12)


def clean_name(text: str) -> str | None:
    """A person's name, or None. It ends up on the bill that the host's assistant reads, so a sentence won't do."""
    kept = "".join(letter if unicodedata.category(letter)[0] in "LMN" or letter in ".'-"
                   else " " * letter.isspace() for letter in unicodedata.normalize("NFC", text))
    name = " ".join(kept.split())
    if (len(name) > 24 or len(name.split()) > 3 or not any(letter.isalpha() for letter in name)
            or untrusted_description(name)["description_flagged"]):
        return None
    return name


# The host

def _own(db: Session, host_id: int) -> GroupOrder | None:
    common.load_user(db, host_id, lock=True)
    return live_group(db, host_id)


def mine(db: Session, host_id: int) -> dict:
    """The host's cart, and the group behind it if there is one."""
    group, cart = live_group(db, host_id), view_cart(db, host_id)
    if group is None:
        return {"cart": cart, "group": None}
    friends = db.scalars(select(GroupFriend).where(GroupFriend.group_id == group.id).order_by(GroupFriend.id))
    return {"cart": cart, "group": {
        "link": group.id,
        "open": group.status == "open" and group.expires_at > common.now(),
        "limit_each": group.limit_each,
        "friends": [{"id": friend.id, "name": friend.name, "total": _total(cart["items"], friend.name)}
                    for friend in friends],
    }}


def start(db: Session, host_id: int, name: str | None, limit_each: int) -> dict:
    if _own(db, host_id):
        return mine(db, host_id)
    host_name = clean_name(name or common.load_user(db, host_id).name or "")
    if host_name is None:
        return common.error("INVALID_INPUT", "What should your friends call you? A first name is enough.")
    cart = db.get(Cart, host_id, populate_existing=True)
    if not cart or not cart.restaurant_id:
        return common.error("CART_EMPTY", "Add a dish first. Your friends then pick from the same restaurant.")
    db.add(GroupOrder(
        id=secrets.token_urlsafe(16), host_id=host_id, host_name=host_name, restaurant_id=cart.restaurant_id,
        limit_each=limit_each, status="open", expires_at=common.now() + LINK_LIVES,
    ))
    db.flush()
    return mine(db, host_id)


def reopen(db: Session, host_id: int) -> dict:
    if group := _own(db, host_id):
        group.status, group.expires_at = "open", common.now() + LINK_LIVES
        db.flush()
    return mine(db, host_id)


def remove(db: Session, host_id: int, friend_id: int) -> dict:
    group = _own(db, host_id)
    friend = db.get(GroupFriend, friend_id, populate_existing=True)
    if not group or not friend or friend.group_id != group.id:
        return common.error("NOT_FOUND")
    db.execute(delete(GroupItem).where(GroupItem.friend_id == friend.id))
    db.delete(friend)
    _changed(db, group)
    return mine(db, host_id)


# Friends

def _find(db: Session, link: str, *, lock: bool = False) -> GroupOrder | None:
    hold(db, link)
    group = db.get(GroupOrder, link)
    if group:
        act_for(db, group.host_id)  # A friend's dishes are part of the host's cart.
    if group and lock:
        # The host's row guards the cart, the bill and the group together.
        common.load_user(db, group.host_id, lock=True)
        db.refresh(group)
    return group if group and group.expires_at > common.now() else None


def _friend(db: Session, group: GroupOrder, secret: str | None) -> GroupFriend | None:
    return secret and db.scalar(select(GroupFriend).where(
        GroupFriend.group_id == group.id, GroupFriend.token_hash == token_hash(secret)))


def _closed(group: GroupOrder) -> dict:
    why = {
        "billed": f"{group.host_name} is looking at the bill, so nothing can change now. "
                  f"Ask {group.host_name} to open the list again.",
        "ordered": f"{group.host_name} has already ordered.",
        "ended": f"{group.host_name} has called this order off.",
    }
    return common.error("GROUP_CLOSED", why[group.status])


def _changed(db: Session, group: GroupOrder) -> None:
    """Every change makes an older bill worthless."""
    db.get(Cart, group.host_id, populate_existing=True).revision += 1
    db.flush()


def _total(items: list[dict], person: str | None) -> int:
    return sum(item["line_total"] for item in items if item["person"] == person)


def look(db: Session, link: str, secret: str | None) -> dict:
    """What anyone with the link may see: who picked what. Never an address, a budget or someone's allergies."""
    group = _find(db, link)
    if group is None:
        return common.error("NOT_FOUND")
    me = _friend(db, group, secret)
    order = track_order(db, group.host_id, group.order_id) if group.order_id else None
    items = order["items"] if order else []
    if group.status in ("open", "billed"):
        items = read_cart(db, common.load_user(db, group.host_id), common.now()).items
    dishes = {dish.id: dish for dish in db.scalars(select(Dish).where(Dish.id.in_({i["dish_id"] for i in items})))}

    def picks(person: str | None) -> list[dict]:
        return [{
            "dish_id": item["dish_id"], "name": item["name"], "quantity": item["quantity"],
            "line_total": item["line_total"],
            "not_for_you": allergen_conflicts(
                me.allergens, dishes[item["dish_id"]].allergens, item["name"]) if me else [],
        } for item in items if item["person"] == person]

    names = db.scalars(select(GroupFriend.name).where(GroupFriend.group_id == group.id).order_by(GroupFriend.id))
    people = [(group.host_name, None), *((name, name) for name in names)]
    return {
        "host": group.host_name,
        "restaurant_name": db.get(Restaurant, group.restaurant_id).name,
        "status": group.status,
        "limit_each": group.limit_each,
        "me": me and {
            "name": me.name, "diet": me.diet, "allergens": me.allergens,
            "unknown_allergens": unknown_allergens(me.allergens), "total": _total(items, me.name),
        },
        "people": [{"name": name, "dishes": picks(person), "total": _total(items, person)} for name, person in people],
        "order": order and {key: order[key] for key in ("status", "minutes_left", "history")},
    }


def menu(db: Session, link: str, secret: str | None) -> dict:
    group = _find(db, link)
    me = group and _friend(db, group, secret)
    if not me:
        return common.error("NOT_FOUND")
    restaurant = db.get(Restaurant, group.restaurant_id)
    _, travel = common.journey(common.load_user(db, group.host_id), restaurant)
    dishes = db.scalars(select(Dish).where(Dish.restaurant_id == restaurant.id).order_by(Dish.id))
    return {"dishes": [dish_info(me, dish, travel) for dish in dishes]}


def join(db: Session, link: str, secret: str | None, *, name: str, diet: str, allergens: list[str]
         ) -> tuple[dict, str | None]:
    """Come in, or change your own name and rules. Someone new also gets a secret that shows it is them again."""
    group = _find(db, link, lock=True)
    if group is None:
        return common.error("NOT_FOUND"), None
    if group.status != "open":
        return _closed(group), None
    cleaned = clean_name(name)
    if cleaned is None:
        return common.error("INVALID_INPUT", "Your first name is enough, in letters."), None
    me, fresh = _friend(db, group, secret), None
    others = db.scalars(select(GroupFriend).where(GroupFriend.group_id == group.id)).all()
    taken = {group.host_name.casefold(), *(friend.name.casefold() for friend in others if friend is not me)}
    if cleaned.casefold() in taken:
        return common.error("INVALID_INPUT", f"{cleaned} is already here. Add a letter, like {cleaned} K."), None
    if me is None:
        if len(others) >= MAX_FRIENDS:
            return common.error("GROUP_CLOSED", f"This order already has {MAX_FRIENDS} friends."), None
        fresh = secrets.token_urlsafe(32)
        me = GroupFriend(group_id=group.id, token_hash=token_hash(fresh))
        db.add(me)
    me.name, me.diet, me.allergens = cleaned, diet, allergens
    _changed(db, group)
    return look(db, link, fresh or secret), fresh


def choose(db: Session, link: str, secret: str | None, dish_id: str, quantity: int) -> dict:
    """Set how many of a dish this friend wants. 0 takes it off."""
    group = _find(db, link, lock=True)
    me = group and _friend(db, group, secret)
    if not me:
        return common.error("NOT_FOUND", "Join this order first.")
    if group.status != "open":
        return _closed(group)
    if not 0 <= quantity <= 20:
        return common.error("QUANTITY_LIMIT")
    dish = db.get(Dish, dish_id.strip().upper(), populate_existing=True)
    if dish is None or dish.restaurant_id != group.restaurant_id:
        return common.error("NOT_FOUND")
    line = db.get(GroupItem, (me.id, dish.id), populate_existing=True)
    before = line.quantity if line else 0

    if quantity > before:
        if conflicts := common.rule_conflicts(me, dish):
            return common.error(conflicts[0], common.refusal_message(me, dish, conflicts[0]))
        host = common.load_user(db, group.host_id)
        restaurant = db.get(Restaurant, group.restaurant_id, populate_existing=True)
        if issue := common.serviceability(host, restaurant, common.now()):
            return common.error(issue)
        items = read_cart(db, host, common.now()).items
        if units(items)[dish.id] - before + quantity > 20:
            return common.error("QUANTITY_LIMIT", "One order holds at most 20 of a dish, for everyone together.")
        total = _total(items, me.name) + (quantity - before) * dish.price
        if total > group.limit_each:
            return common.error("OVER_LIMIT", f"That would be ₹{total}. {group.host_name} set a limit of "
                                              f"₹{group.limit_each} each.")
    if quantity == 0 and line:
        db.delete(line)
    elif line:
        line.quantity = quantity
    elif quantity:
        db.add(GroupItem(friend_id=me.id, dish_id=dish.id, quantity=quantity))
    if quantity != before:
        _changed(db, group)
    return look(db, link, secret)
