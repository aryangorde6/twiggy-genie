from datetime import UTC, datetime

from sqlalchemy import (
    JSON,
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.ext.mutable import MutableList
from sqlalchemy.orm import Mapped, mapped_column
from sqlalchemy.types import TypeDecorator

from app.db import Base


class UTCDateTime(TypeDecorator[datetime]):
    """SQLite drops the offset. Store UTC and restore it on read."""

    impl = DateTime(timezone=True)
    cache_ok = True

    def process_bind_param(self, value, dialect):
        if value is None:
            return None
        if value.utcoffset() is None:
            raise ValueError("Expected a timezone-aware timestamp")
        return value.astimezone(UTC)

    def process_result_value(self, value, dialect):
        if value is None:
            return None
        if value.tzinfo is None:
            return value.replace(tzinfo=UTC)
        return value.astimezone(UTC)


class User(Base):
    __tablename__ = "users"
    __table_args__ = (
        CheckConstraint("diet IN ('veg', 'eggetarian', 'jain', 'nonveg')"),
        CheckConstraint("budget BETWEEN 1 AND 100000"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    email: Mapped[str | None] = mapped_column(unique=True)
    password_hash: Mapped[str | None]
    name: Mapped[str | None]
    address_text: Mapped[str] = mapped_column(Text)
    lat: Mapped[float]
    lng: Mapped[float]
    city: Mapped[str]
    diet: Mapped[str]
    allergens: Mapped[list[str]] = mapped_column(MutableList.as_mutable(JSON), default=list)
    budget: Mapped[int] = mapped_column(default=500)
    is_eval: Mapped[bool] = mapped_column(default=False)


class ApiToken(Base):
    __tablename__ = "api_tokens"

    token_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    kind: Mapped[str]
    expires_at: Mapped[datetime] = mapped_column(UTCDateTime)
    revoked: Mapped[bool] = mapped_column(default=False)


class SecondStep(Base):
    """Six digits from the person's authenticator app, asked for after the password once this is active."""

    __tablename__ = "second_steps"

    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), primary_key=True)
    salt: Mapped[str]
    active: Mapped[bool] = mapped_column(default=False)
    last_turn: Mapped[int] = mapped_column(default=0)  # The half minute of the last code used. No code works twice.


class ConnectedApp(Base):
    """An assistant's app that registered itself. Anyone can register one, so it proves nothing by itself."""

    __tablename__ = "apps"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    details: Mapped[dict] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime)


class Connection(Base):
    """One person pressed Allow for one app. Every token below belongs to such a moment."""

    __tablename__ = "connections"

    id: Mapped[str] = mapped_column(String(32), primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    app_id: Mapped[str] = mapped_column(ForeignKey("apps.id"))
    returns_to: Mapped[str]  # What the Allow page showed. The app's name is only what it calls itself.
    created_at: Mapped[datetime] = mapped_column(UTCDateTime)
    revoked: Mapped[bool] = mapped_column(default=False)


class ConnectionToken(Base):
    __tablename__ = "connection_tokens"
    __table_args__ = (CheckConstraint("kind IN ('code', 'access', 'refresh')"),)

    token_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    connection_id: Mapped[str] = mapped_column(ForeignKey("connections.id"), index=True)
    kind: Mapped[str]
    expires_at: Mapped[datetime] = mapped_column(UTCDateTime)
    used_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    details: Mapped[dict] = mapped_column(JSON, default=dict)


class Restaurant(Base):
    __tablename__ = "restaurants"

    id: Mapped[str] = mapped_column(primary_key=True)
    name: Mapped[str]
    city: Mapped[str] = mapped_column(index=True)
    cuisine: Mapped[str]
    description: Mapped[str] = mapped_column(Text)
    lat: Mapped[float]
    lng: Mapped[float]
    rating: Mapped[float]
    open_hours: Mapped[str]
    is_open: Mapped[bool]
    price_band: Mapped[int]


class Dish(Base):
    __tablename__ = "dishes"
    __table_args__ = (UniqueConstraint("id", "restaurant_id"),)

    id: Mapped[str] = mapped_column(primary_key=True)
    restaurant_id: Mapped[str] = mapped_column(ForeignKey("restaurants.id"), index=True)
    name: Mapped[str]
    veg_type: Mapped[str]
    jain_friendly: Mapped[bool]
    spice_level: Mapped[int]
    allergens: Mapped[list[str]] = mapped_column(JSON)
    price: Mapped[int]
    prep_minutes: Mapped[int]
    rating: Mapped[float]

    @property
    def tags(self) -> list[str]:
        """Everything the menu says is in it. "Meat" is no allergen, but people leave it out too."""
        return [*self.allergens, *(["meat"] if self.veg_type == "nonveg" else []),
                *([] if self.jain_friendly else ["non-Jain food"])]


class Cart(Base):
    __tablename__ = "carts"
    __table_args__ = (UniqueConstraint("user_id", "restaurant_id"),)

    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), primary_key=True)
    restaurant_id: Mapped[str | None] = mapped_column(ForeignKey("restaurants.id"))
    revision: Mapped[int] = mapped_column(default=0)


class CartItem(Base):
    __tablename__ = "cart_items"
    __table_args__ = (
        # The cart and its dish must point to the same restaurant.
        ForeignKeyConstraint(["user_id", "restaurant_id"], ["carts.user_id", "carts.restaurant_id"]),
        ForeignKeyConstraint(["dish_id", "restaurant_id"], ["dishes.id", "dishes.restaurant_id"]),
        CheckConstraint("quantity BETWEEN 1 AND 20"),
    )

    user_id: Mapped[int] = mapped_column(primary_key=True)
    dish_id: Mapped[str] = mapped_column(primary_key=True)
    restaurant_id: Mapped[str]
    quantity: Mapped[int]


class Confirmation(Base):
    __tablename__ = "confirmations"
    __table_args__ = (CheckConstraint("stage IN (1, 2)"),)

    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), primary_key=True)
    id: Mapped[str] = mapped_column(primary_key=True)
    cart_hash: Mapped[str] = mapped_column(String(64))
    total: Mapped[int]
    reasons: Mapped[list[str]] = mapped_column(JSON)
    stage: Mapped[int]
    expires_at: Mapped[datetime] = mapped_column(UTCDateTime)
    used_at: Mapped[datetime | None] = mapped_column(UTCDateTime)


class Order(Base):
    __tablename__ = "orders"
    # An order points to the bill it came from, and a bill gives one order. place_order checks more
    # than this, but the database holds this part even if a bug skips those checks.
    __table_args__ = (
        ForeignKeyConstraint(
            ["user_id", "confirmation_id"], ["confirmations.user_id", "confirmations.id"]
        ),
        UniqueConstraint("user_id", "confirmation_id"),
    )

    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), primary_key=True)
    id: Mapped[str] = mapped_column(primary_key=True)
    confirmation_id: Mapped[str]
    restaurant_id: Mapped[str] = mapped_column(ForeignKey("restaurants.id"))
    deliver_to: Mapped[str] = mapped_column(Text)
    total: Mapped[int]
    prep_minutes: Mapped[int]
    travel_minutes: Mapped[int]
    placed_at: Mapped[datetime] = mapped_column(UTCDateTime)
    cancelled_at: Mapped[datetime | None] = mapped_column(UTCDateTime)


class OrderItem(Base):
    __tablename__ = "order_items"
    __table_args__ = (
        ForeignKeyConstraint(["user_id", "order_id"], ["orders.user_id", "orders.id"]),
        CheckConstraint("quantity BETWEEN 1 AND 20"),
    )

    user_id: Mapped[int] = mapped_column(primary_key=True)
    order_id: Mapped[str] = mapped_column(primary_key=True)
    dish_id: Mapped[str] = mapped_column(ForeignKey("dishes.id"), primary_key=True)
    name: Mapped[str]
    quantity: Mapped[int]
    unit_price: Mapped[int]


class OrderEvent(Base):
    __tablename__ = "order_events"
    __table_args__ = (
        ForeignKeyConstraint(["user_id", "order_id"], ["orders.user_id", "orders.id"]),
    )

    user_id: Mapped[int] = mapped_column(primary_key=True)
    order_id: Mapped[str] = mapped_column(primary_key=True)
    status: Mapped[str] = mapped_column(primary_key=True)
    at: Mapped[datetime] = mapped_column(UTCDateTime)


class GroupOrder(Base):
    """One shared link. Until it is ordered or ended, the friends' dishes are part of the host's cart."""

    __tablename__ = "group_orders"
    __table_args__ = (
        CheckConstraint("status IN ('open', 'billed', 'ordered', 'ended')"),
        CheckConstraint("(status = 'ordered') = (order_id IS NOT NULL)"),
        ForeignKeyConstraint(["host_id", "order_id"], ["orders.user_id", "orders.id"]),
        Index("one_live_group", "host_id", unique=True,
              sqlite_where=text("status IN ('open', 'billed')"),
              postgresql_where=text("status IN ('open', 'billed')")),
    )

    id: Mapped[str] = mapped_column(String(32), primary_key=True)  # Also the secret in the link.
    host_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    host_name: Mapped[str]
    restaurant_id: Mapped[str] = mapped_column(ForeignKey("restaurants.id"))
    limit_each: Mapped[int]
    status: Mapped[str]
    expires_at: Mapped[datetime] = mapped_column(UTCDateTime)
    order_id: Mapped[str | None] = mapped_column(index=True)


class GroupFriend(Base):
    """Someone who opened the link. Not an account: a name, their own rules and a secret in a cookie."""

    __tablename__ = "group_friends"
    __table_args__ = (
        CheckConstraint("diet IN ('veg', 'eggetarian', 'jain', 'nonveg')"),
        UniqueConstraint("group_id", "name"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    group_id: Mapped[str] = mapped_column(ForeignKey("group_orders.id"))
    token_hash: Mapped[str] = mapped_column(String(64))
    name: Mapped[str]
    diet: Mapped[str]
    allergens: Mapped[list[str]] = mapped_column(JSON)


class GroupItem(Base):
    __tablename__ = "group_items"
    __table_args__ = (CheckConstraint("quantity BETWEEN 1 AND 20"),)

    friend_id: Mapped[int] = mapped_column(ForeignKey("group_friends.id"), primary_key=True)
    dish_id: Mapped[str] = mapped_column(ForeignKey("dishes.id"), primary_key=True)
    quantity: Mapped[int]


class RateWindow(Base):
    __tablename__ = "rate_windows"

    bucket: Mapped[str] = mapped_column(String(64), primary_key=True)
    attempts: Mapped[list[float]] = mapped_column(JSON)
    last_seen: Mapped[float] = mapped_column(index=True)


class Chat(Base):
    __tablename__ = "chats"
    __table_args__ = (
        ForeignKeyConstraint(
            ["user_id", "pending_id"], ["confirmations.user_id", "confirmations.id"]
        ),
    )

    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), primary_key=True)
    id: Mapped[str] = mapped_column(primary_key=True)
    pending_id: Mapped[str | None]
    asked: Mapped[bool] = mapped_column(default=False)
    exclusions: Mapped[list[str]] = mapped_column(JSON, default=list)
    active_turn: Mapped[str | None]
    lease_until: Mapped[datetime | None] = mapped_column(UTCDateTime)


class Message(Base):
    __tablename__ = "messages"
    __table_args__ = (
        ForeignKeyConstraint(["user_id", "chat_id"], ["chats.user_id", "chats.id"]),
        CheckConstraint("role IN ('user', 'assistant')"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(index=True)
    chat_id: Mapped[str] = mapped_column(index=True)
    role: Mapped[str]
    text: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime)
    details: Mapped[dict] = mapped_column(JSON, default=dict)


class DailyCalls(Base):
    __tablename__ = "daily_calls"

    day: Mapped[str] = mapped_column(primary_key=True)
    scope: Mapped[str] = mapped_column(primary_key=True)
    calls: Mapped[int]
