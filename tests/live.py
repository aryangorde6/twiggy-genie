"""A bound loopback socket and a fresh database per server."""

import socket
import time
from contextlib import contextmanager
from threading import Thread

import httpx
import uvicorn
from sqlalchemy.orm import sessionmaker

from app.config import Settings
from app.db import make_engine
from app.main import create_app
from tests.databases import as_the_app, database


@contextmanager
def running_server(model=None, settings=None):
    """A client for the server, with the app itself as `client.app`, and sessions of the test's own that see every row."""
    with database() as database_url, socket.socket() as sock:
        engine, watching = make_engine(as_the_app(database_url)), make_engine(database_url)
        sessions = sessionmaker(engine)
        options = settings or Settings(mcp_allowed_hosts="127.0.0.1:*,twiggy.example.org")
        api = create_app(sessions, options, model=model)
        sock.bind(("127.0.0.1", 0))
        url = f"http://127.0.0.1:{sock.getsockname()[1]}"
        server = uvicorn.Server(uvicorn.Config(
            api, lifespan="on", log_config=None, ws="none", proxy_headers=False,
        ))
        thread = Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
        thread.start()
        try:
            deadline = time.monotonic() + 10
            while thread.is_alive() and not server.started and time.monotonic() < deadline:
                time.sleep(0.01)
            assert server.started
            with httpx.Client(base_url=url, trust_env=False, timeout=10) as client:
                assert client.get("/healthz").json() == {"status": "ok"}
                client.app = api
                yield client, sessionmaker(watching)
        finally:
            server.should_exit = True
            thread.join(timeout=10)
            engine.dispose()
            watching.dispose()
            assert not thread.is_alive()
