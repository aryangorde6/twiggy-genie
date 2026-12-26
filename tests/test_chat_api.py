import json
import secrets
from pathlib import Path
from tempfile import TemporaryDirectory

import httpx

from app.agent.llm import Reply, ScriptedModel
from app.config import Settings
from app.models import Chat
from tests.live import running_server


def signup(client, email):
    response = client.post("/api/signup", json={
        "email": email, "password": secrets.token_urlsafe(), "diet": "veg",
        "city": "Mumbai", "allergens": [],
    })
    assert response.status_code == 200
    client.headers["Origin"] = str(client.base_url).rstrip("/")


def send(client, message, chat_id=None):
    payload = {"message": message, "chat_id": chat_id}
    events = []
    with client.stream("POST", "/api/chat", json=payload) as response:
        assert response.status_code == 200
        assert response.headers["content-type"].startswith("text/event-stream")
        assert response.headers["cache-control"] == "no-store"
        for line in response.iter_lines():
            if line.startswith("event: "):
                event = line[7:]
            elif line.startswith("data: "):
                assert "confirmation_id" not in line
                events.append((event, json.loads(line[6:])))
    assert events[-1][0] == "done"
    return events


def test_live_chat_sse_owns_approval_and_protects_order_history():
    model = ScriptedModel([
        Reply(tool="add_to_cart", arguments={"dish_id": "D0027", "quantity": 10}),
        Reply(tool="preview_order"),
    ])
    with running_server(model) as (client, sessions):
        for route in ["/api/cart", "/api/orders", "/api/orders/other", "/api/chat/other"]:
            assert client.get(route).status_code == 401
        signup(client, "one@example.org")
        assert client.post("/api/chat", headers={"Origin": "https://other.example.org"},
                           json={"message": "yes"}).status_code == 403
        first = send(client, "add ten Medu Vadas")
        cid = first[-1][1]["chat_id"]
        assert all(v["chat_id"] == cid for _, v in first)
        assert {name for name, _ in first} >= {"tool_call", "tool_result", "preview", "text", "cart"}
        assert all("label" in v for k, v in first if k == "tool_call")
        assert all("milliseconds" in v and "result" in v for k, v in first if k == "tool_result")
        with sessions() as db:
            key = db.get(Chat, (1, cid)).pending_id
        assert client.get("/api/cart").json()["total"] > 2000
        assert client.get("/api/orders").json()["orders"] == []
        with httpx.Client(base_url=client.base_url, trust_env=False) as other:
            signup(other, "two@example.org")
            assert other.get("/api/chat/" + cid).status_code == 404
            assert other.post("/api/chat", json={"message": "yes", "chat_id": cid}).status_code == 404
            second = send(client, "yes", cid)
            assert {"guardrail", "preview"} <= {name for name, _ in second}
            assert not client.get("/api/orders").json()["orders"]
            third = send(client, "confirm", cid)
            order = next(v for k, v in third if k == "order_status")
            assert order["status"] == "PLACED" and not any(k == "text" for k, _ in third)
            path = "/api/orders/" + order["order_id"]
            assert client.get(path).json()["total"] == order["total"]
            assert len(client.get("/api/orders").json()["orders"]) == 1
            assert other.get(path).status_code == 404 and other.get("/api/orders").json()["orders"] == []
            assert other.get("/api/cart").json()["items"] == []
            assert client.get("/api/cart").json()["items"] == []
        history = client.get("/api/chat/" + cid)
        assert len(history.json()["messages"]) == 6
        if key in history.text or key in repr(model.requests):
            raise AssertionError("Approval escaped the server")


def test_dishes_from_earlier_in_the_chat_are_read_again_for_the_same_person():
    class Forgetful:
        """Shows two dishes, and later types one of them itself instead of asking for the list."""

        def generate(self, system, messages, tools, reserve):
            reserve()
            if messages[-1]["role"] != "tool":
                return Reply(text=f"Then this one.\n1. {self.dishes[1]['name']}, ₹{self.dishes[1]['price']}")
            self.dishes = [dish for venue in messages[-1]["result"]["restaurants"] for dish in venue["matching_dishes"]][:2]
            return Reply(tool="show_dishes", arguments={"dish_ids": [dish["id"] for dish in self.dishes], "message": "Here."})

    model = Forgetful()
    with running_server(model) as (client, _):
        signup(client, "list@example.org")
        first = send(client, "dosa")
        second = send(client, "which of them is lighter?", first[-1][1]["chat_id"])
        assert [dish["id"] for name, value in second if name == "dishes" for dish in value["dishes"]] == [model.dishes[1]["id"]]


def test_message_limit_and_daily_model_limit_are_separate():
    settings = Settings(chat_messages_per_minute=2, daily_model_call_limit=1)
    with running_server(ScriptedModel([Reply(text="Hello!")]), settings) as (client, _):
        signup(client, "limited@example.org")
        assert ("text" in [name for name, _ in send(client, "hello")])
        assert any(k == "error" and v["code"] == "DAILY_LIMIT" for k, v in send(client, "hello"))
        assert client.post("/api/chat", json={"message": "hello"}).status_code == 429


def test_a_crowd_waiting_for_answers_does_not_hold_up_a_new_visitor():
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event, Semaphore

    crowd, thinking, release = 45, Semaphore(0), Event()

    class Slow(ScriptedModel):
        def generate(self, *args):
            thinking.release()
            release.wait(20)
            return Reply(text="Hello!")

    settings = Settings(chat_messages_per_minute=crowd)
    with running_server(Slow([]), settings) as (client, _), ThreadPoolExecutor(crowd) as people:
        signup(client, "crowd@example.org")
        answers = [people.submit(send, client, "what goes well with rain?") for _ in range(crowd)]
        try:
            for _ in range(crowd):
                assert thinking.acquire(timeout=5)
            assert client.get("/", timeout=2).status_code == 200
        finally:
            release.set()
        assert all("text" in [name for name, _ in answer.result()] for answer in answers)


def test_static_site_headers_with_fixture(monkeypatch):
    with TemporaryDirectory(dir=Path(__file__).parents[1]) as directory:
        root = Path(directory)
        (root / "index.html").write_text("<title>Test page</title>", encoding="utf-8")
        monkeypatch.setattr("app.main.WEB", root)
        with running_server() as (client, _):
            response = client.get("/")
            assert response.status_code == 200 and "Test page" in response.text
            csp = response.headers["content-security-policy"]
            assert "script-src 'self';" in csp and "unsafe-inline" not in csp
            assert response.headers["x-content-type-options"] == "nosniff"
            assert response.headers["x-frame-options"] == "DENY"
            assert client.get("/healthz").json() == {"status": "ok"}


def test_dropped_stream_unlocks_before_garbage_collection():
    import gc
    import time
    from threading import Event

    entered, release = Event(), Event()

    class PauseOnce(ScriptedModel):
        def generate(self, *args):
            entered.set()
            release.wait(3)
            return super().generate(*args)

    model = PauseOnce([Reply(tool="view_cart"), Reply(text="Ready.")])
    with running_server(model) as (client, sessions):
        signup(client, "dropped@example.org")
        gc.disable()
        try:
            with client.stream("POST", "/api/chat", json={"message": "check cart"}) as response:
                lines = response.iter_lines()
                cid = next(json.loads(line[6:])["chat_id"] for line in lines if line.startswith("data: "))
                assert entered.wait(3)
                with sessions() as db:
                    from app.services.common import now
                    seconds = (db.get(Chat, (1, cid)).lease_until - now()).total_seconds()
            release.set()
            for _ in range(60):
                with sessions() as db:
                    if not db.get(Chat, (1, cid)).active_turn:
                        break
                time.sleep(.025)
            else:
                raise AssertionError("dropped chat stayed locked")
            assert 70 < seconds <= 90
            assert send(client, "continue", cid)[-1][0] == "done"
            history = client.get("/api/chat/" + cid).json()["messages"]
            assert all(m["text"].strip() for m in history)
        finally:
            release.set()
            gc.enable()


def test_chat_takes_a_test_token_and_new_accounts_share_one_address_cap():
    settings = Settings(daily_model_calls_per_address=3)
    with running_server(ScriptedModel([Reply(text="Hello!")] * 9), settings) as (client, _):
        codes = []
        for _ in range(4):
            token = client.post("/api/eval/token", json={
                "diet": "veg", "allergens": [], "city": "Mumbai"}).json()["token"]
            with httpx.Client(base_url=client.base_url, trust_env=False, timeout=10,
                              headers={"Authorization": f"Bearer {token}"}) as api:
                codes.append([v["code"] for k, v in send(api, "hello") if k == "error"])
        assert codes == [[], [], [], ["USER_DAILY_LIMIT"]]
