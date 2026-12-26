from collections import Counter
from dataclasses import dataclass, field
from datetime import datetime

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.guardrails import (
    allergen_conflicts,
    allergen_warning,
    confirmation_reasons,
    normalize_allergens,
    unknown_allergens,
)
from app.models import Cart, CartItem, Dish, GroupFriend, GroupItem, GroupOrder, Restaurant, User
from app.services import common


def _profile(user: User) -> dict:
    return {
        "name": user.name,
        "city": user.city,
        "address_text": user.address_text,
        "diet": user.diet,
        "allergens": normalize_allergens(user.allergens),
        "unknown_allergens": unknown_allergens(user.allergens),
        "budget": user.budget,
    }


def get_my_profile(db: Session, user_id: int) -> dict:
    from app.services.orders import recent_orders, usual_dish

    user = common.load_user(db, user_id)
    return {**_profile(user), "recent_orders": recent_orders(db, user_id),
            "usual": usual_dish(db, user)}


def add_allergy(db: Session, user_id: int, allergen: str) -> dict:
    user = common.load_user(db, user_id, lock=True)
    user.allergens = normalize_allergens([*user.allergens, allergen])
    db.flush()
    return get_my_profile(db, user_id)


def live_group(db: Session, host_id: int) -> GroupOrder | None:
    """The group order whose dishes are in this shopper's cart now."""
    return db.scalar(
        select(GroupOrder).where(GroupOrder.host_id == host_id, GroupOrder.status.in_(("open", "billed")))
        .execution_options(populate_existing=True)
    )


def friends_picks(db: Session, *which) -> list[tuple[GroupFriend, int, Dish]]:
    return db.execute(
        select(GroupFriend, GroupItem.quantity, Dish)
        .join(GroupItem, GroupItem.friend_id == GroupFriend.id)
        .join(GroupOrder, GroupOrder.id == GroupFriend.group_id).join(Dish, Dish.id == GroupItem.dish_id)
        .where(*which).order_by(GroupFriend.id, Dish.id).execution_options(populate_existing=True)
    ).all()


def _line(dish: Dish, quantity: int, person: str | None = None) -> dict:
    return {
        "dish_id": dish.id,
        "name": dish.name,
        "quantity": quantity,
        "unit_price": dish.price,
        "line_total": dish.price * quantity,
        "person": person,
    }


@dataclass
class CartSnapshot:
    cart: Cart | None
    items: list[dict]
    prep: int
    travel: int
    conflicts: dict[str, str]
    restaurant_name: str | None = None
    notes: list[str] = field(default_factory=list)

    @property
    def total(self) -> int:
        return sum(item["line_total"] for item in self.items)

    @property
    def eta_minutes(self) -> int:
        return self.prep + self.travel

    def summary(self, user: User) -> dict:
        warnings = [*self.conflicts.values(), *self.notes]
        warnings.extend(confirmation_reasons(self.total, user.budget))
        unknown = unknown_allergens(user.allergens)
        if unknown:
            warnings.append(allergen_warning(unknown))
        return {
            "restaurant_id": self.cart.restaurant_id if self.cart else None,
            "restaurant_name": self.restaurant_name,
            "items": self.items,
            "total": self.total,
            "eta_minutes": self.eta_minutes,
            "warnings": warnings,
        }


def read_cart(db: Session, user: User, at: datetime) -> CartSnapshot:
    cart = db.get(Cart, user.id, populate_existing=True)
    if not cart or not cart.restaurant_id:
        return CartSnapshot(cart, [], 0, 0, {})

    restaurant = db.get(Restaurant, cart.restaurant_id, populate_existing=True)
    _, travel = common.journey(user, restaurant)
    issue = common.serviceability(user, restaurant, at)
    conflicts = {}
    items = []
    prep = 0
    lines = db.execute(
        select(CartItem, Dish).join(Dish, CartItem.dish_id == Dish.id)
        .where(CartItem.user_id == user.id).order_by(CartItem.dish_id)
        .execution_options(populate_existing=True)
    )
    for line, dish in lines:
        if dish.restaurant_id != cart.restaurant_id:
            conflicts["DIFFERENT_RESTAURANT"] = common.MESSAGES["DIFFERENT_RESTAURANT"]
        if not 1 <= line.quantity <= 20:
            conflicts["QUANTITY_LIMIT"] = common.MESSAGES["QUANTITY_LIMIT"]
        for code in common.unsafe_reasons(user, dish):
            conflicts.setdefault(code, common.refusal_message(user, dish, code))
        prep = max(prep, dish.prep_minutes)
        items.append(_line(dish, line.quantity))

    notes = {}
    group = live_group(db, user.id)
    for friend, quantity, dish in friends_picks(db, GroupOrder.id == group.id) if group else []:
        name = friend.name
        for code in common.rule_conflicts(friend, dish):
            conflicts.setdefault(code, f"{name}'s {dish.name} does not fit {name}'s own rules any more.")
        # It all arrives in one bag, so say so when a friend's dish is dangerous for the host.
        for allergen in allergen_conflicts(user.allergens, dish.allergens, dish.name):
            notes[name, dish.name, allergen] = (
                f"{name}'s {dish.name} has {allergen.replace('_', ' ')}, which you are allergic to. Keep it apart.")
        if unknown_allergens(friend.allergens):
            notes[name] = f"{name} has an allergy that this menu does not list. Ask the restaurant."
        prep = max(prep, dish.prep_minutes)
        items.append(_line(dish, quantity, name))
    if max(units(items).values(), default=0) > 20:
        conflicts["QUANTITY_LIMIT"] = "One order holds at most 20 of a dish, for everyone together."
    if issue:
        conflicts[issue] = common.MESSAGES[issue]
    return CartSnapshot(cart, items, prep, travel, conflicts, restaurant.name, list(notes.values()))


def units(items: list[dict]) -> Counter:
    """How many of each dish the kitchen has to make, whoever picked them."""
    count = Counter()
    for item in items:
        count[item["dish_id"]] += item["quantity"]
    return count


def view_cart(db: Session, user_id: int) -> dict:
    user = common.load_user(db, user_id)
    return read_cart(db, user, common.now()).summary(user)


def _change_item(db: Session, user_id: int, dish_id: str, quantity: int, *, add: bool) -> dict:
    dish_id = dish_id.strip().upper()
    if type(quantity) is not int or not (1 if add else 0) <= quantity <= 20:
        return common.error("QUANTITY_LIMIT")
    user = common.load_user(db, user_id, lock=True)
    at = common.now()
    cart = db.get(Cart, user_id, populate_existing=True)
    item = db.get(CartItem, (user_id, dish_id), populate_existing=True)
    if not add and not item:
        return common.error("NOT_FOUND", "This dish is not in the cart.")

    # Removal must remain possible after a closure or a profile change.
    if quantity == 0:
        db.delete(item)
        db.flush()
        remaining = db.scalar(select(CartItem.dish_id).where(CartItem.user_id == user_id).limit(1))
        if remaining is None and not live_group(db, user_id):
            cart.restaurant_id = None
    else:
        dish = db.get(Dish, dish_id, populate_existing=True)
        if not dish:
            return common.error("NOT_FOUND", "No dish has this id. Take the id from a search or a menu.")
        if conflicts := common.unsafe_reasons(user, dish):
            return common.error(conflicts[0], common.refusal_message(user, dish, conflicts[0]))
        restaurant = db.get(Restaurant, dish.restaurant_id, populate_existing=True)
        if issue := common.serviceability(user, restaurant, at):
            return common.error(issue)
        if cart and cart.restaurant_id not in (None, restaurant.id):
            return common.error("DIFFERENT_RESTAURANT", "Your group order at another restaurant is still open. Clear your "
                                "cart to call it off, then switch." if live_group(db, user_id) else None)
        if item and add:
            quantity += item.quantity
        if quantity > 20:
            return common.error("QUANTITY_LIMIT")

        if not cart:
            cart = Cart(user_id=user_id, revision=0)
            db.add(cart)
        if item:
            if item.quantity == quantity:
                return read_cart(db, user, at).summary(user)
            item.quantity = quantity
        else:
            cart.restaurant_id = restaurant.id
            db.flush()
            db.add(CartItem(
                user_id=user_id, restaurant_id=restaurant.id, dish_id=dish_id, quantity=quantity
            ))

    cart.revision += 1
    db.flush()
    return read_cart(db, user, at).summary(user)


def add_to_cart(db: Session, user_id: int, dish_id: str, quantity: int = 1) -> dict:
    return _change_item(db, user_id, dish_id, quantity, add=True)


def update_cart_item(db: Session, user_id: int, dish_id: str, quantity: int) -> dict:
    return _change_item(db, user_id, dish_id, quantity, add=False)


def empty_cart(db: Session, cart: Cart) -> None:
    db.execute(delete(CartItem).where(CartItem.user_id == cart.user_id))
    cart.restaurant_id = None
    cart.revision += 1
    db.flush()


def clear_cart(db: Session, user_id: int) -> dict:
    user = common.load_user(db, user_id, lock=True)
    cart = db.get(Cart, user_id, populate_existing=True)
    if group := live_group(db, user_id):
        group.status = "ended"
    if cart and cart.restaurant_id:
        empty_cart(db, cart)
    return read_cart(db, user, common.now()).summary(user)
