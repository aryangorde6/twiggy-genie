from datetime import UTC, datetime, timedelta, timezone

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.exc import IntegrityError

from app.config import Settings
from app.db import make_engine
from app.models import ApiToken, Cart, CartItem, Dish, Restaurant
from app.seed import seed
from tests.databases import SERVER, database


def test_configuration(monkeypatch):
    assert Settings().database_url.startswith("sqlite:")
    assert Settings().sim_speed == 1
    assert not Settings().enforce_open_hours
    monkeypatch.setenv("DATABASE_URL", "sqlite://")
    monkeypatch.setenv("SIM_SPEED", "60")
    monkeypatch.setenv("ENFORCE_OPEN_HOURS", "true")
    settings = Settings.from_env()
    assert settings.database_url == "sqlite://"
    assert settings.sim_speed == 60
    assert settings.enforce_open_hours
    with pytest.raises(ValueError):
        Settings(sim_speed=0)


def test_seed_is_idempotent_and_keeps_ids(db):
    seed(db)
    assert list(db.scalars(select(Restaurant.id).order_by(Restaurant.id))) == [
        f"R{i:03}" for i in range(1, 121)
    ]
    assert list(db.scalars(select(Dish.id).order_by(Dish.id))) == [
        f"D{i:04}" for i in range(1, 3001)
    ]
    assert db.get(Dish, "D0001").restaurant_id == "R001"
    assert db.get(Dish, "D0001").price == 343
    db.get(Restaurant, "R001").is_open = False
    db.delete(db.get(Dish, "D3000"))
    db.flush()
    seed(db)
    assert db.scalar(select(func.count()).select_from(Dish)) == 3000
    assert not db.get(Restaurant, "R001").is_open


def test_timestamps_round_trip_as_utc(db, make_user):
    local = datetime(2026, 12, 22, 18, tzinfo=timezone(timedelta(hours=5, minutes=30)))
    token = ApiToken(token_hash="0" * 64, user_id=make_user().id, kind="eval", expires_at=local)
    db.add(token)
    db.flush()
    db.expire_all()
    assert token.expires_at.tzinfo == UTC
    assert token.expires_at == local


def test_database_also_rejects_cross_restaurant_items(db, make_user):
    uid = make_user().id
    db.add(Cart(user_id=uid, restaurant_id="R001"))
    db.flush()
    db.add(CartItem(user_id=uid, restaurant_id="R001", dish_id="D0026", quantity=1))
    with pytest.raises(IntegrityError):
        db.flush()


@pytest.mark.skipif(not SERVER, reason="needs TEST_DATABASE_URL")
def test_a_dropped_connection_is_replaced_before_anyone_notices():
    with database() as url:
        engine, admin = make_engine(url), make_engine(SERVER)
        try:
            with engine.connect() as connection:
                assert connection.scalar(select(func.count()).select_from(Dish)) == 3000
            with admin.connect() as connection:
                dropped = connection.scalar(text(
                    "SELECT count(pg_terminate_backend(pid)) FROM pg_stat_activity WHERE datname = :name"
                ), {"name": engine.url.database})
            assert dropped == 1
            with engine.connect() as connection:
                assert connection.scalar(select(func.count()).select_from(Dish)) == 3000
        finally:
            engine.dispose()
            admin.dispose()
