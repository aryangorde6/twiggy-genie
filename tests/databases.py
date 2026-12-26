"""Throwaway databases for tests. The catalogue is loaded once, then copied for each test.

SQLite by default. Set TEST_DATABASE_URL to a Postgres server and a superuser there, and the same suite runs on it.
Only databases named twiggy_test_* are ever created or dropped. The app under test signs in as twiggy_test_app,
which the row rules hold for, as they do on the real server. The tests look on as the superuser, who sees everything.
"""

import os
import shutil
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from sqlalchemy import make_url, text

from app.db import make_engine
from app.seed import initialize

SERVER = os.getenv("TEST_DATABASE_URL")
APP = "twiggy_test_app"
ROOT = Path(__file__).parents[1]
_template: dict[str, object] = {}


def _admin(statement: str) -> None:
    engine = make_engine(SERVER).execution_options(isolation_level="AUTOCOMMIT")
    try:
        with engine.connect() as connection:
            connection.execute(text(statement))
    finally:
        engine.dispose()


def _named(name: str) -> str:
    return make_url(SERVER).set(database=name).render_as_string(hide_password=False)


def as_the_app(url: str) -> str:
    """The same database, signed in the way the app is."""
    if not SERVER:
        return url
    return make_url(url).set(username=APP, password="local-test-only").render_as_string(hide_password=False)


def _seeded(url: str) -> None:
    engine = make_engine(as_the_app(url))
    initialize(engine)
    engine.dispose()


def template() -> str:
    """The seeded original: a file path for SQLite or a database name for Postgres."""
    if not _template:
        if SERVER:
            name = f"twiggy_test_{uuid4().hex}"
            # Two suites may start at the same moment, so somebody else may have made the role already.
            _admin(f"DO $$ BEGIN CREATE ROLE {APP} LOGIN PASSWORD 'local-test-only'; "
                   "EXCEPTION WHEN duplicate_object OR unique_violation THEN NULL; END $$")
            _admin(f"CREATE DATABASE {name} OWNER {APP}")
            _seeded(_named(name))
            _template["name"] = name
        else:
            directory = TemporaryDirectory(dir=ROOT)
            path = f"{directory.name}/catalogue.db"
            _seeded(f"sqlite:///{path}")
            _template.update(name=path, directory=directory)
    return str(_template["name"])


def remove_template() -> None:
    if SERVER and _template:
        _admin(f"DROP DATABASE {_template['name']} WITH (FORCE)")
    elif _template:
        _template["directory"].cleanup()
    _template.clear()


@contextmanager
def database(*, seeded: bool = True):
    """Yield the URL of a fresh database."""
    if SERVER:
        name = f"twiggy_test_{uuid4().hex}"
        source = f" TEMPLATE {template()}" if seeded else ""
        _admin(f"CREATE DATABASE {name} OWNER {APP}{source}")
        try:
            yield _named(name)
        finally:
            _admin(f"DROP DATABASE {name} WITH (FORCE)")
    else:
        with TemporaryDirectory(dir=ROOT) as directory:
            path = f"{directory}/test.db"
            if seeded:
                shutil.copyfile(template(), path)
            yield f"sqlite:///{path}"
