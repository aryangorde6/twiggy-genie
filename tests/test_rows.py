"""The row rules in Postgres: whose rows a transaction sees and changes, whatever its query asks for."""

import logging
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import event, func, select, text, update
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import sessionmaker

from app.auth import token_hash
from app.config import Settings
from app.db import Base, make_engine
from app.models import ApiToken, Cart, CartItem, ConnectedApp, Message, Order, User
from app.rows import RULES, SHARED, act_for, hold, new_user_id, protect
from tests.databases import ROOT, SERVER, as_the_app
from tests.live import running_server
from tests.test_security import Person

on_postgres = pytest.mark.skipif(not SERVER, reason="needs TEST_DATABASE_URL")
TABLES = [table for table in Base.metadata.sorted_tables if table.name in RULES]


def test_every_table_has_a_rule_or_holds_nothing_about_a_person():
    assert RULES.keys() | SHARED == Base.metadata.tables.keys() and not RULES.keys() & SHARED


@pytest.fixture(scope="module")
def town():
    """Two people who have done everything there is to do, the app's own sessions, and the test's, which see it all."""
    options = Settings(mcp_allowed_hosts="127.0.0.1:*", secret_key="s" * 32)
    with running_server(settings=options) as (http, everything):
        people = {}
        for name in ("Asha", "Ravi"):
            person, friend = Person(http, name), Person(http)
            for _ in range(2):
                person.send("POST", "/api/cart/items", {"dish_id": "D0001", "quantity": 1})
                bill = person.send("POST", "/api/orders/preview").json()["confirmation_id"]
                person.send("POST", "/api/orders", {"confirmation_id": bill})
            person.send("POST", "/api/cart/items", {"dish_id": "D0001", "quantity": 1})
            link = person.send("POST", "/api/group", {"limit_each": 900}).json()["group"]["link"]
            friend.send("POST", f"/api/groups/{link}/me", {"name": "Fay", "diet": "nonveg", "allergens": []})
            assert friend.send("PUT", f"/api/groups/{link}/dishes/D0001", {"quantity": 1}).status_code == 200
            assert person.send("POST", "/api/chat", {"message": "dosa please"}).status_code == 200
            assert person.send("POST", "/api/second-step", {"password": "correct passphrase"}).status_code == 200
            app = {"client_id": person.send("POST", "/register", {"redirect_uris": ["https://x.example/cb"]}).json()["client_id"]}
            person.send("POST", "/api/connect", app | {"redirect_uri": "https://x.example/cb", "code_challenge": "x" * 43, "allow": True})
            with everything() as db:
                people[name] = db.scalar(select(User.id).where(User.name == name))
        engine = make_engine(as_the_app(everything.kw["bind"].url.render_as_string(hide_password=False)))
        yield people["Asha"], people["Ravi"], sessionmaker(engine), everything
        engine.dispose()
        while Person.browsers:
            Person.browsers.pop().close()


def seen(sessions, user_id=None) -> dict[str, set[str]]:
    """What a query without any condition brings back."""
    with sessions() as db:
        if user_id:
            act_for(db, user_id)
        return {table.name: set(map(repr, db.execute(select(table)).all())) for table in TABLES}


@on_postgres
def test_a_query_that_forgets_whose_rows_it_wants_gets_only_yours(town):
    asha, ravi, sessions, everything = town
    whole, hers, his, nobodys = seen(everything), seen(sessions, asha), seen(sessions, ravi), seen(sessions)
    for table in RULES:
        assert hers[table] and his[table], f"{table} is empty, so this proves nothing"
        assert not hers[table] & his[table] and hers[table] | his[table] == whole[table], table
        assert not nobodys[table], table


@on_postgres
def test_nobody_can_write_into_somebody_elses_rows(town):
    asha, ravi, sessions, everything = town
    before = seen(everything, None)
    with sessions() as db:
        act_for(db, asha)
        for table in (Order, CartItem, User):
            changed = db.execute(update(table).values({"total": 1} if table is Order else {"quantity": 9} if table is CartItem else {"budget": 9}))
            assert 0 < changed.rowcount < len(before[table.__tablename__])
        assert not db.execute(update(Order).where(Order.user_id == ravi).values(total=1)).rowcount
        db.rollback()
        act_for(db, asha)
        with pytest.raises(DBAPIError, match="row-level security"):
            db.add(Message(user_id=ravi, chat_id=chat_of(everything, ravi), role="user", text="yes", created_at=func.now()))
            db.flush()
    assert seen(everything) == before


@on_postgres
def test_a_refused_sign_up_leaves_no_address_in_the_database_log(town):
    """Postgres logs the detail of an error, such as the email that is already taken. With row rules it keeps that back."""
    asha, _, sessions, everything = town
    with everything() as db:
        taken = db.get(User, asha)
        copy = {column.key: getattr(taken, column.key) for column in User.__table__.columns if column.key != "id"}
    for look, said in ((everything, True), (sessions, False)):
        with look() as db, pytest.raises(DBAPIError) as refused:
            db.add(User(id=new_user_id(db), **copy))
            db.flush()
        assert (copy["email"] in str(refused.value.orig.diag.message_detail)) == said


@on_postgres
def test_a_second_start_leaves_the_tables_alone(town):
    """Changing a rule locks its table, and another copy of the app may be serving people."""
    _, _, sessions, _ = town
    said = []
    event.listen(sessions.kw["bind"], "before_cursor_execute", lambda _c, _cur, statement, *_: said.append(statement))
    with sessions.kw["bind"].begin() as connection:
        protect(connection)
        assert not [statement for statement in said if statement.startswith(("ALTER", "DROP", "CREATE"))]
        connection.exec_driver_sql("ALTER TABLE orders DISABLE ROW LEVEL SECURITY")
        protect(connection)
    assert sum(statement.startswith("CREATE POLICY") for statement in said) == 1


@on_postgres
def test_the_daily_clean_up_forgets_only_who_cannot_come_back(town):
    asha, ravi, _, everything = town
    clean_up = (ROOT / "deploy/clean-up.sql").read_text()
    with everything.begin() as db:
        shoppers = {name: User(is_eval=name != "guest", email="guest-1@guest.invalid" if name == "guest" else None, address_text="x", lat=1, lng=1,
                               city="Pune", diet="veg", allergens=[]) for name in ("old", "today", "guest")}
        db.add_all(shoppers.values())
        db.flush()
        for name, days in (("old", -2), ("today", 0.5), ("guest", -3)):
            who = shoppers[name].id
            db.add(ApiToken(token_hash=token_hash(name), user_id=who, kind="eval", expires_at=datetime.now(UTC) + timedelta(days=days)))
            db.add(Cart(user_id=who, restaurant_id="R001"))
            db.flush()
            db.add(CartItem(user_id=who, restaurant_id="R001", dish_id="D0001", quantity=1))
        numbers = {name: person.id for name, person in shoppers.items()}
        for days in (39, 41):  # Two apps that registered, and nobody ever let in.
            db.add(ConnectedApp(id=f"idle-{days}", details={}, created_at=datetime.now(UTC) - timedelta(days=days)))
    before = seen(everything)
    with everything.kw["bind"].connect() as connection:
        for _ in range(2):
            connection.connection.driver_connection.execute(clean_up)  # As psql runs it, with its own BEGIN and COMMIT.
    after = seen(everything)
    with everything() as db:
        left = set(db.scalars(select(User.id)).all())
        assert db.get(ConnectedApp, "idle-39") and not db.get(ConnectedApp, "idle-41")
    assert {asha, ravi, numbers["today"]} == left and not {numbers["old"], numbers["guest"]} & left
    assert len(before["cart_items"] - after["cart_items"]) == len(before["carts"] - after["carts"]) == 2
    for table in ("orders", "order_items", "messages", "chats", "group_orders", "group_friends", "connections", "confirmations"):
        assert after[table] == before[table], table


def chat_of(everything, user_id: int) -> str:
    with everything() as db:
        return db.scalar(select(Message.chat_id).where(Message.user_id == user_id))


@on_postgres
def test_a_key_shows_one_row_and_is_forgotten_with_the_transaction(town):
    asha, _, sessions, everything = town
    with everything() as db:
        mine = db.scalar(select(ApiToken.token_hash).where(ApiToken.user_id == asha))
    with sessions() as db:
        hold(db, mine)
        assert db.scalars(select(ApiToken.token_hash)).all() == [mine] and not db.scalars(select(Order)).all()
        hold(db, token_hash("a guess"))
        assert not db.scalars(select(ApiToken)).all()
        act_for(db, asha)
        assert db.scalars(select(Order)).all()
        # The same connection serves the next person. Nothing of this one may be left on it.
        same = db.scalar(text("SELECT pg_backend_pid()"))
        db.commit()
        assert db.scalar(text("SELECT pg_backend_pid()")) == same and not db.scalars(select(Order)).all()


@on_postgres
def test_the_app_is_no_superuser_and_says_so_if_it_ever_is(town, caplog):
    _, _, sessions, everything = town
    with sessions() as db:
        assert db.scalar(text("SELECT NOT rolsuper AND NOT rolbypassrls AND NOT rolcreaterole FROM pg_roles WHERE rolname = current_user"))
        with pytest.raises(DBAPIError):
            db.execute(text("COPY (SELECT 1) TO PROGRAM 'true'"))
    for engine, warned in ((sessions.kw["bind"], False), (everything.kw["bind"], True)):
        caplog.clear()
        with caplog.at_level(logging.WARNING), engine.begin() as connection:
            protect(connection)
        assert ("ignores the row rules" in caplog.text) == warned
