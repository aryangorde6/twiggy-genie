"""Run with python -m app.seed to create the schema and import the catalogue."""

import json
from pathlib import Path

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.orm import Session

from app.db import Base, SessionLocal, engine
from app.models import Dish, Restaurant

DATA = Path(__file__).resolve().parents[1] / "data"


def seed(session: Session) -> None:
    insert = sqlite_insert if session.get_bind().dialect.name == "sqlite" else pg_insert
    for model, expected in ((Restaurant, 120), (Dish, 3000)):
        if session.scalar(select(func.count()).select_from(model)) == expected:
            continue
        path = DATA / f"{model.__tablename__}.json"
        rows = json.loads(path.read_text(encoding="utf-8"))
        if len({row["id"] for row in rows}) != expected:
            raise ValueError(f"Unexpected number of unique ids in {path.name}")
        # Also safe if two instances start together or an import was incomplete.
        statement = insert(model.__table__).on_conflict_do_nothing(index_elements=["id"])
        session.execute(statement, rows)


if __name__ == "__main__":
    Base.metadata.create_all(engine)
    with SessionLocal.begin() as session:
        seed(session)
