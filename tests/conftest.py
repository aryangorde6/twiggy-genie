import pytest
from sqlalchemy.orm import Session

from app.db import make_engine
from app.geo import CITY_CENTRES
from app.models import User
from tests.databases import database, remove_template


@pytest.fixture(scope="session", autouse=True)
def catalogue_template():
    yield
    remove_template()


@pytest.fixture(scope="session")
def catalogue():
    with database() as url:
        engine = make_engine(url)
        yield engine
        engine.dispose()


@pytest.fixture
def db(catalogue):
    with Session(catalogue) as session:
        yield session
        session.rollback()


@pytest.fixture
def make_user(db):
    def create(city="Bengaluru", diet="nonveg", allergens=(), budget=500):
        lat, lng = CITY_CENTRES[city]
        user = User(
            address_text=f"{city} centre", lat=lat, lng=lng, city=city, diet=diet,
            allergens=list(allergens), budget=budget, is_eval=True,
        )
        db.add(user)
        db.flush()
        return user

    return create
