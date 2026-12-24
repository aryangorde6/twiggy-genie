"""What both proofs share: a real server in its own process, and a shopper's side of /mcp.

Only the standard library and SQLAlchemy are used here. Nothing is imported from the app, so a
mistake in it can't hide itself.
"""

import json
import os
import signal
import socket
import subprocess
import sys
import threading
from contextlib import contextmanager
from hashlib import sha256
from http.client import HTTPConnection, HTTPException
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic, sleep

from sqlalchemy import create_engine, text

ROOT = Path(__file__).parents[1]
RESULTS = ROOT / "app/web/break/proof.json"
LOST = (OSError, HTTPException)  # The answer never arrived.


class Server:
    """uvicorn as it runs in production, so it can be killed the way a real one dies."""

    def __init__(self, database_url: str):
        with socket.socket() as free:
            free.bind(("127.0.0.1", 0))
            self.port = free.getsockname()[1]
        # Each simulated shopper has an address of their own, as they would behind the real proxy.
        self.env = os.environ | {"DATABASE_URL": database_url, "TRUSTED_PROXY_CIDRS": "127.0.0.1/32"}

    def start(self) -> None:
        self.process = subprocess.Popen(
            [sys.executable, "-m", "uvicorn", "app.main:app", "--port", str(self.port),
             "--log-level", "critical", "--no-proxy-headers"], cwd=ROOT, env=self.env)
        end = monotonic() + 30
        while monotonic() < end and self.process.poll() is None:
            connection = HTTPConnection("127.0.0.1", self.port, timeout=2)
            try:
                connection.request("GET", "/healthz")
                if connection.getresponse().read():
                    return
            except LOST:
                sleep(0.05)
            finally:
                connection.close()
        raise RuntimeError("The server did not start.")

    def kill(self) -> None:
        """No warning and no clean-up. The same as kill -9, or pulling the plug."""
        self.process.send_signal(signal.SIGKILL)
        self.process.wait()


@contextmanager
def server(database_url: str | None):
    with TemporaryDirectory() as directory:
        running = Server(database_url or f"sqlite:///{directory}/proof.db")
        running.start()
        try:
            yield running
        finally:
            running.process.terminate()
            running.process.wait()


class Lines:
    """One open connection per thread, so thousands of calls don't need thousands of sockets."""

    def __init__(self):
        self.here, self.all = threading.local(), []

    def __enter__(self) -> "Lines":
        return self

    def __exit__(self, *_) -> None:
        for connection in self.all:
            connection.close()

    def to(self, port: int) -> HTTPConnection:
        if not hasattr(self.here, "connection"):
            self.here.connection = HTTPConnection("127.0.0.1", port, timeout=30)
            self.all.append(self.here.connection)
        return self.here.connection


class Shopper:
    """One person with a token, calling tools over HTTP as any assistant does."""

    def __init__(self, lines: Lines, port: int, number: int, profile: dict):
        self.lines, self.port = lines, port
        self.address = f"10.{number >> 16 & 255}.{number >> 8 & 255}.{number & 255}"
        self.token = self._post("/api/eval/token", profile)["token"]

    def _post(self, path: str, body: dict, *, signal_lasts: float | None = None) -> dict:
        connection = self.lines.to(self.port)
        headers = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream",
                   "X-Forwarded-For": self.address}
        if path == "/mcp":
            headers["Authorization"] = f"Bearer {self.token}"
        try:
            connection.request("POST", path, json.dumps(body), headers)
            if signal_lasts is not None:
                sleep(signal_lasts)
                raise ConnectionResetError("The shopper lost their signal while waiting.")
            return json.loads(connection.getresponse().read())
        except LOST:
            connection.close()
            raise

    def call(self, tool: str, *, signal_lasts: float | None = None, **arguments) -> dict:
        reply = self._post("/mcp", {"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                                    "params": {"name": tool, "arguments": arguments}},
                           signal_lasts=signal_lasts)
        return json.loads(reply["result"]["content"][0]["text"])


def ledger(database_url: str) -> dict[str, list[dict]]:
    """Every order in the database, by the shopper's token. What the server said plays no part."""
    engine = create_engine(database_url.replace("postgresql://", "postgresql+psycopg://", 1))
    with engine.connect() as db:
        rows = db.execute(text(
            "SELECT t.token_hash, o.id, o.total, o.restaurant_id, o.deliver_to, i.dish_id, i.quantity "
            "FROM orders o JOIN api_tokens t ON t.user_id = o.user_id "
            "JOIN order_items i ON i.user_id = o.user_id AND i.order_id = o.id")).mappings().all()
    engine.dispose()
    orders: dict[str, dict[str, dict]] = {}
    for row in rows:
        order = orders.setdefault(row["token_hash"], {}).setdefault(row["id"], {
            "id": row["id"], "total": row["total"], "restaurant_id": row["restaurant_id"],
            "deliver_to": row["deliver_to"], "dishes": {}})
        order["dishes"][row["dish_id"]] = row["quantity"]
    return {token: list(found.values()) for token, found in orders.items()}


def orders_of(shopper: Shopper, book: dict[str, list[dict]]) -> list[dict]:
    return book.get(sha256(shopper.token.encode()).hexdigest(), [])


def save(name: str, result: dict) -> None:
    results = json.loads(RESULTS.read_text()) if RESULTS.exists() else {}
    RESULTS.write_text(json.dumps(results | {name: result}, indent=2) + "\n")
