"""Row rules inside Postgres: a second lock behind the code's own checks.

Every transaction says who it works for, and the database then shows and changes only that person's rows, even
if one of our queries forgets to ask. While it isn't known yet who somebody is, a request sees only the row whose
key it holds: a token's hash, a group's link, or the email that is logging in. SQLite has no such rules.
"""

import logging

from sqlalchemy import Connection, func, select
from sqlalchemy.orm import Session

_ME = "NULLIF(current_setting('app.shopper', true), '')::int"
_KEY = "NULLIF(current_setting('app.key', true), '')"
RULES = {
    "users": f"id = {_ME} OR email = {_KEY}",
    "api_tokens": f"user_id = {_ME} OR token_hash = {_KEY}",
    "connections": f"user_id = {_ME} OR id = {_KEY}",
    "connection_tokens": f"token_hash = {_KEY} OR connection_id IN (SELECT id FROM connections)",
    "group_orders": f"host_id = {_ME} OR id = {_KEY}",
    # These two follow the rule of the table they ask.
    "group_friends": "group_id IN (SELECT id FROM group_orders)",
    "group_items": "friend_id IN (SELECT id FROM group_friends)",
} | {table: f"user_id = {_ME}" for table in (
    "second_steps", "carts", "cart_items", "confirmations", "orders", "order_items", "order_events", "chats", "messages")}
# The menu, the apps that registered themselves, and two counters. Nothing in them belongs to a person.
SHARED = {"restaurants", "dishes", "apps", "rate_windows", "daily_calls"}


def protect(connection: Connection) -> None:
    """Runs at every start, so a changed rule needs no migration."""
    for table, rule in RULES.items():
        for statement in (
            f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY", f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY",
            f"DROP POLICY IF EXISTS own_rows ON {table}", f"CREATE POLICY own_rows ON {table} USING ({rule})",
        ):
            connection.exec_driver_sql(statement)
    if connection.exec_driver_sql("SELECT rolsuper OR rolbypassrls FROM pg_roles WHERE rolname = current_user").scalar():
        logging.getLogger(__name__).warning("This database role ignores the row rules. Use one that is not a superuser.")


def _tell(db: Session, name: str, value: str) -> None:
    """Until the end of this transaction, so the next one on the same connection starts with nothing."""
    if db.get_bind().dialect.name == "postgresql":
        db.execute(select(func.set_config(name, value, True)))


def act_for(db: Session, user_id: int) -> None:
    _tell(db, "app.shopper", str(user_id))


def hold(db: Session, key: str) -> None:
    _tell(db, "app.key", key)


def new_user_id(db: Session) -> int | None:
    """A new person's number, before their row exists. The database takes the row only from that person."""
    if db.get_bind().dialect.name != "postgresql":
        return None
    user_id = db.scalar(select(func.nextval("users_id_seq")))
    act_for(db, user_id)
    return user_id
