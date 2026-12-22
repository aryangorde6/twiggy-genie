import pytest
from sqlalchemy.orm import Session

from app.db import Base, make_engine
from app.geo import CITY_CENTRES
from app.models import User
from app.seed import seed


@pytest.fixture(scope="session")
def catalogue():
    engine = make_engine("sqlite://")
    Base.metadata.create_all(engine)
    with Session(engine) as session, session.begin():
        seed(session)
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
