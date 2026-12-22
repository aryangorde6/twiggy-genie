"""A bound loopback socket and a file database per test module."""

import socket
import time
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread

import httpx
import uvicorn
from sqlalchemy.orm import sessionmaker

from app.config import Settings
from app.db import make_engine
from app.main import create_app


@contextmanager
def running_server(model=None, settings=None):
    with TemporaryDirectory(dir=Path(__file__).parents[1]) as directory, socket.socket() as sock:
        engine = make_engine(f"sqlite:///{directory}/live.db")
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
                yield client, sessions
        finally:
            server.should_exit = True
            thread.join(timeout=10)
            engine.dispose()
            assert not thread.is_alive()
