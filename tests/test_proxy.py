import asyncio
import secrets
from pathlib import Path
from tempfile import TemporaryDirectory

import httpx
from sqlalchemy.orm import sessionmaker

from app import auth
from app.config import Settings
from app.db import make_engine
from app.main import create_app


def test_public_url_and_only_trusted_peer_can_forward(monkeypatch):
    public = "https://twiggy.example.org"
    seen = []
    monkeypatch.setattr(auth, "allow_request", lambda db, ip, action, limit: seen.append(ip) or True)

    async def exercise(app, peer, expected):
        transport = httpx.ASGITransport(app=app, client=(peer, 5012))
        headers = {"Origin": public, "X-Forwarded-For": "192.0.2.88, 198.51.100.27"}
        async with httpx.AsyncClient(transport=transport, base_url="http://127.0.0.1:8000") as client:
            profile = {"city": "Mumbai", "diet": "veg", "allergens": []}
            signup = profile | {"email": f"{peer}@example.org", "password": secrets.token_urlsafe()}
            response = await client.post("/api/signup", headers=headers, json=signup)
            assert response.status_code == 200
            assert "secure" in response.headers["set-cookie"].lower()
            assert seen[-1] == expected
            token = (await client.post("/api/eval/token", headers=headers, json=profile)).json()["token"]
            assert seen[-1] == expected
            headers.update({"Host": "twiggy.example.org", "Authorization": f"Bearer {token}"})
            assert (await client.get("/mcp", headers=headers)).status_code == 405
            headers["Origin"] = "http://127.0.0.1:8000"
            assert (await client.post("/api/signup", headers=headers, json=signup)).status_code == 403

    async def run(sessions):
        options = Settings(public_url=public, trusted_proxy_cidrs="192.0.2.0/24")
        app = create_app(sessions, options)
        async with app.router.lifespan_context(app):
            await exercise(app, "203.0.113.8", "203.0.113.8")
            await exercise(app, "192.0.2.15", "198.51.100.27")

    with TemporaryDirectory(dir=Path(__file__).parents[1]) as directory:
        engine = make_engine(f"sqlite:///{directory}/proxy.db")
        try:
            asyncio.run(run(sessionmaker(engine)))
        finally:
            engine.dispose()
