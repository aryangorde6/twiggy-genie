"""What the server prints about requests. Some addresses hold a secret, and a log is no place for it."""

import os
import socket
import subprocess
import sys
import time

import httpx

from tests.databases import as_the_app, database


def test_the_access_log_never_holds_a_link_a_bill_or_a_search(tmp_path):
    """Run the server the way the container does, and read what it printed."""
    with database() as url, socket.socket() as free:
        free.bind(("127.0.0.1", 0))
        port = free.getsockname()[1]
        free.close()
        with open(tmp_path / "log", "w") as log:
            server = subprocess.Popen([sys.executable, "-m", "uvicorn", "app.main:app", "--port", str(port)],
                                      env={**os.environ, "DATABASE_URL": as_the_app(url)}, stdout=log, stderr=log)
        try:
            with httpx.Client(base_url=f"http://127.0.0.1:{port}", trust_env=False, timeout=10) as http:
                for _ in range(100):
                    try:
                        http.get("/healthz")
                        break
                    except httpx.TransportError:
                        time.sleep(0.1)
                link, bill = "L" * 22, "B" * 43
                http.get(f"/api/groups/{link}")
                http.get(f"/api/groups/{link}/menu?x=1")
                http.put(f"/api/groups/{link}/dishes/D0001", json={"quantity": 1})
                http.get(f"/api/orders/preview/{bill}")
                http.get("/api/restaurants", params={"query": "soup for my kidney disease"})
        finally:
            server.terminate()
            server.wait(timeout=15)
    printed = (tmp_path / "log").read_text()
    assert "LLLL" not in printed and "BBBB" not in printed and "kidney" not in printed
    assert "GET /api/groups/.../menu?... " in printed and "GET /api/orders/preview/... " in printed
    assert "GET /api/restaurants?... " in printed
