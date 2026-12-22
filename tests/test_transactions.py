from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from threading import Barrier

import pytest
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import sessionmaker

from app.db import make_engine
from app.geo import CITY_CENTRES
from app.models import Order, User
from app.services.cart import add_to_cart, view_cart
from app.services.orders import place_order, preview_order
from tests.databases import database


@pytest.fixture
def sessions():
    with database() as url:
        engine = make_engine(url)
        factory = sessionmaker(engine)
        with factory.begin() as db:
            lat, lng = CITY_CENTRES["Bengaluru"]
            db.add(User(
                id=1, address_text="Centre", city="Bengaluru", lat=lat, lng=lng,
                diet="veg", is_eval=True,
            ))
        yield factory
        engine.dispose()


@pytest.mark.parametrize("same_id", [True, False])
def test_racing_requests_place_once(sessions, same_id):
    with sessions.begin() as db:
        add_to_cart(db, 1, "D0001")
        first = preview_order(db, 1)["confirmation_id"]
        second = first if same_id else preview_order(db, 1)["confirmation_id"]

    barrier = Barrier(2)

    def place(key):
        with sessions.begin() as db:
            barrier.wait(timeout=5)
            return place_order(db, 1, key)

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(place, [first, second]))
    assert sum(r.get("status") == "PLACED" for r in results) == 1
    assert [r["error"]["code"] for r in results if "error" in r] == [
        "CONFIRMATION_USED" if same_id else "CART_CHANGED"
    ]
    with sessions.begin() as db:
        assert db.scalar(select(func.count()).select_from(Order).where(Order.user_id == 1)) == 1
        assert view_cart(db, 1)["items"] == []


@pytest.mark.parametrize("bill", ["already used", "never shown", "someone else's", None])
def test_the_database_itself_refuses_an_order_without_its_own_bill(sessions, bill):
    """Write the row directly, as a bug that skipped place_order would."""
    with sessions.begin() as db:
        lat, lng = CITY_CENTRES["Bengaluru"]
        db.add(User(
            id=2, address_text="Centre", city="Bengaluru", lat=lat, lng=lng, diet="veg",
            is_eval=True,
        ))
        db.flush()
        for uid in (1, 2):
            add_to_cart(db, uid, "D0001")
        used = preview_order(db, 1)["confirmation_id"]
        assert place_order(db, 1, used)["status"] == "PLACED"
        restaurant = db.scalar(select(Order.restaurant_id))
        keys = {"already used": used, "someone else's": preview_order(db, 2)["confirmation_id"]}
    with pytest.raises(IntegrityError), sessions.begin() as db:
        db.add(Order(
            user_id=1, id="forged", confirmation_id=keys.get(bill, bill), restaurant_id=restaurant,
            deliver_to="Centre", total=1, prep_minutes=1, travel_minutes=1,
            placed_at=datetime.now(timezone.utc),
        ))
    with sessions.begin() as db:
        assert db.scalar(select(func.count()).select_from(Order)) == 1


def test_rollback_restores_confirmation_and_cart(sessions):
    with sessions.begin() as db:
        add_to_cart(db, 1, "D0001")
        key = preview_order(db, 1)["confirmation_id"]
    with sessions() as db:
        assert place_order(db, 1, key)["status"] == "PLACED"
        db.rollback()
    with sessions.begin() as db:
        assert db.scalar(select(Order.id).where(Order.user_id == 1)) is None
        assert view_cart(db, 1)["total"] == 343
        assert place_order(db, 1, key)["status"] == "PLACED"


def test_simultaneous_startup_uses_one_catalogue():
    from app.models import Dish, Restaurant
    from app.seed import initialize

    with database(seeded=False) as url:
        engines = [make_engine(url), make_engine(url)]
        barrier = Barrier(2)

        def start(engine):
            barrier.wait(timeout=5)
            initialize(engine)

        with ThreadPoolExecutor(max_workers=2) as pool:
            list(pool.map(start, engines))
        for engine in engines:
            with engine.connect() as connection:
                assert connection.scalar(select(func.count()).select_from(Restaurant)) == 120
                assert connection.scalar(select(func.count()).select_from(Dish)) == 3000
            engine.dispose()
