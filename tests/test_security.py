"""The usual ways in, tried on every address the app has, so a new address is covered on the day it is added."""

import json
import re
import threading
from collections import Counter

import httpx
import pytest
from sqlalchemy import event, func, select, update
from sqlalchemy.engine import Engine
from sqlalchemy.orm import sessionmaker

from app import auth
from app.config import Settings
from app.db import Base, make_engine
from app.main import create_app
from app.models import ConnectedApp, Connection, RateWindow
from tests.databases import database
from tests.live import running_server

PROFILE = {"city": "Bengaluru", "diet": "nonveg", "allergens": [], "budget": 1500}
MARK = "zq9x"
HOSTILE = [f"{MARK}' OR '1'='1", f"{MARK}') UNION SELECT NULL,NULL--", f"{MARK}'||(SELECT pg_sleep(3))||'", f"{MARK}%(x)s:y",
           f"{MARK}\x00tail", f"{MARK}{MARK}\ud800"]
# These start something new and never read the visitor's cookie, so another site gains nothing by calling them.
WITHOUT_A_COOKIE = {"/api/eval/token", "/api/login", "/api/signup"}


def addresses() -> list[tuple[str, str]]:
    found = set()

    def walk(routes):
        for route in routes:
            if getattr(route, "methods", None):
                found.update((method, route.path) for method in route.methods - {"HEAD", "OPTIONS"})
            walk(getattr(getattr(route, "original_router", None), "routes", []))

    walk(create_app().router.routes)
    return sorted(found, key=lambda one: one[::-1])


class Person:
    """Someone in a browser of their own."""

    browsers = []

    def __init__(self, http, name=None):
        self.http = httpx.Client(base_url=http.base_url, trust_env=False, timeout=15)
        self.browsers.append(self.http)
        self.origin = str(http.base_url).rstrip("/")
        if name:
            account = PROFILE | {"email": f"{name}@example.org", "password": "correct passphrase", "name": name}
            assert self.http.post("/api/signup", json=account).status_code == 200

    def send(self, method, path, body=None, **headers):
        headers = {"Origin": self.origin} | headers
        return self.http.request(method, path, json=body, headers={k: v for k, v in headers.items() if v is not None})


@pytest.fixture(scope="module")
def shop():
    """Asha has one of everything: a cart, a bill, an order, a chat, a connected app and friends on her order."""
    with running_server(settings=Settings(mcp_allowed_hosts="127.0.0.1:*", chat_messages_per_minute=1000)) as (http, sessions):
        asha, friend = Person(http, "Asha"), Person(http)
        dish = {"dish_id": "D0001", "quantity": 1}
        asha.send("POST", "/api/cart/items", dish)
        bill = asha.send("POST", "/api/orders/preview").json()["confirmation_id"]
        order = asha.send("POST", "/api/orders", {"confirmation_id": bill}).json()["order_id"]
        asha.send("POST", "/api/cart/items", dish)
        link = asha.send("POST", "/api/group", {"limit_each": 900}).json()["group"]["link"]
        assert friend.send("POST", f"/api/groups/{link}/me", {"name": "Fay", "diet": "nonveg", "allergens": []}).status_code == 200
        said = asha.send("POST", "/api/chat", {"message": "dosa please"}).text
        client = asha.send("POST", "/register", {"redirect_uris": ["https://x.example/cb"]}).json()["client_id"]
        asked = {"client_id": client, "redirect_uri": "https://x.example/cb", "code_challenge": "x" * 43}
        assert asha.send("POST", "/api/connect", asked | {"allow": True}).status_code == 200
        with sessions() as db:
            connection = db.scalar(select(Connection.id))
        ids = {
            "order_id": order, "dish_id": "D0001", "restaurant_id": "R001", "link": link, "connection_id": connection,
            "chat_id": json.loads(re.search(r"data: (\{.*\})", said)[1])["chat_id"],
            "friend_id": asha.send("GET", "/api/group").json()["group"]["friends"][0]["id"],
            "confirmation_id": asha.send("POST", "/api/orders/preview").json()["confirmation_id"],
        }
        bodies = {
            "/api/cart/items": dish, "/api/cart/items/{dish_id}": {"quantity": 3}, "/api/profile": {"budget": 77},
            "/api/orders": {"confirmation_id": ids["confirmation_id"]}, "/api/chat": {"message": "yes", "chat_id": ids["chat_id"]},
            "/api/group": {"limit_each": 500, "name": "Mal"}, "/api/connect": asked | {"allow": False},
            "/api/groups/{link}/dishes/{dish_id}": {"quantity": 9},
            "/api/groups/{link}/me": {"name": "Eve", "diet": "veg", "allergens": []},
            "/api/eval/token": PROFILE, "/api/login": {"email": "asha@example.org", "password": "correct passphrase"},
            "/api/signup": PROFILE | {"email": "new@example.org", "password": "correct passphrase"},
            "/api/second-step": {"password": "correct passphrase"}, "/api/second-step/on": {"code": "123456"},
            "/api/second-step/off": {"code": "123456"},
        }
        yield http, sessions, asha, friend, ids, bodies
        while Person.browsers:
            Person.browsers.pop().close()


def rows(sessions) -> dict[str, list[str]]:
    """Everything the database holds about people."""
    shared = {"restaurants", "dishes", "rate_windows", "daily_calls"}
    with sessions() as db:
        return {table.name: sorted(map(repr, db.execute(select(table)).all()))
                for table in Base.metadata.sorted_tables if table.name not in shared}


def test_another_persons_ids_open_nothing(shop):
    http, sessions, asha, _, ids, bodies = shop
    mallory, stranger = Person(http, "Mallory"), Person(http)
    token = mallory.send("POST", "/api/mcp/token").json()["token"]
    before = rows(sessions)
    for method, path in addresses():
        if "{" not in path and path not in ("/api/orders", "/api/chat"):
            continue
        address, body = path.format(**ids), None if method in ("GET", "DELETE") else bodies.get(path)
        for who, ask in {"signed in": lambda: mallory.send(method, address, body),
                         "with a token": lambda: stranger.send(method, address, body, Authorization=f"Bearer {token}"),
                         "a stranger": lambda: stranger.send(method, address, body)}.items():
            answer = ask()
            if answer.status_code == 200:
                # What is left: the public menu, Mallory's own empty list, and a group's page for whoever has the link.
                assert path in ("/api/restaurants/{restaurant_id}/menu", "/api/orders", "/api/groups/{link}"), (who, method, path)
                assert path != "/api/orders" or answer.json() == {"orders": []}, who
            else:
                assert answer.status_code in (401, 403, 404, 409), (who, method, path, answer.status_code)
    after = rows(sessions)
    assert not {table: gone for table in before if (gone := set(before[table]) - set(after[table]))}


@pytest.mark.parametrize("origin", [None, "null", "https://evil.example", "http://127.0.0.1.evil.example"])
def test_another_site_cannot_use_a_visitors_cookie(shop, origin):
    _, sessions, asha, friend, ids, bodies = shop
    before = rows(sessions)
    for method, path in addresses():
        if method == "GET" or not path.startswith("/api/") or path in WITHOUT_A_COOKIE:
            continue
        browser = friend if path.startswith("/api/groups/") else asha
        assert browser.send(method, path.format(**ids), bodies.get(path), Origin=origin).status_code == 403, (method, path)
    if origin:
        for path in ("/api/login", "/api/signup"):
            assert asha.send("POST", path, bodies[path], Origin=origin).status_code == 403
    assert rows(sessions) == before


def test_other_sites_may_only_read_what_apps_need_to_connect(shop):
    _, _, asha, _, ids, _ = shop
    open_to_all = set()
    for method, path in [*addresses(), ("GET", "/js/api.js"), ("GET", "/openapi.json")]:
        if path.endswith("/events"):
            continue
        asked = {"Origin": "https://evil.example", "Access-Control-Request-Method": method}
        for answer in (asha.send("OPTIONS", path.format(**ids), **asked), asha.send("GET", path.format(**ids), Origin=asked["Origin"])):
            assert "access-control-allow-credentials" not in answer.headers
            if "access-control-allow-origin" in answer.headers:
                open_to_all.add(path)
    assert open_to_all == {"/token", "/register", "/.well-known/oauth-authorization-server",
                           "/.well-known/oauth-protected-resource", "/.well-known/oauth-protected-resource/mcp"}


def test_hostile_text_never_becomes_part_of_a_statement(shop, monkeypatch):
    """Every text a visitor can send reaches the database beside the statement, never inside it."""
    http, _, asha, _, ids, bodies = shop
    monkeypatch.setattr(auth, "allow_request", lambda *_, **__: True)
    token = http.post("/api/eval/token", json=PROFILE).json()["token"]
    inside, codes = [], Counter()

    def read(_connection, _cursor, statement, *_):
        if MARK in statement:
            inside.append(statement)

    def send(method, address, body=None, **headers):
        content = None if body is None else json.dumps(body).encode()  # Writes the broken letter as \ud800, as an attacker would.
        answer = asha.http.request(method, address, content=content, headers={"Content-Type": "application/json", "Origin": asha.origin} | headers)
        assert answer.status_code < 500 and "INTERNAL_ERROR" not in answer.text, (method, address, body)
        codes[answer.status_code] += 1

    event.listen(Engine, "before_cursor_execute", read)
    try:
        for text in HOSTILE:
            quoted = str(httpx.QueryParams({"q": text.encode("utf-8", "replace").decode()}))[2:].replace("+", "%20")
            for method, path in addresses():
                if "{" in path and not path.endswith("/events"):
                    send(method, re.sub(r"\{\w+\}", quoted, path), None if method in ("GET", "DELETE") else bodies.get(path))
            for name in ("query", "cuisine"):
                send("GET", f"/api/restaurants?{name}={quoted}")
            for path, body in bodies.items():
                for name, value in body.items():
                    if isinstance(value, (str, list)) and path != "/api/signup":
                        send("POST", path.format(**ids), body | {name: [text] if isinstance(value, list) else text})
            send("GET", "/api/profile", Cookie=f"{auth.COOKIE_NAME}={quoted}")
            for tool, name in (("search_restaurants", "query"), ("get_menu", "restaurant_id"), ("add_to_cart", "dish_id"),
                               ("place_order", "confirmation_id"), ("track_order", "order_id"), ("add_allergy", "allergen")):
                send("POST", "/mcp", {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": tool, "arguments": {name: text}}},
                     Authorization=f"Bearer {token}", Accept="application/json")
    finally:
        event.remove(Engine, "before_cursor_execute", read)
    assert not inside and sum(codes.values()) > 200


def test_a_password_may_hold_any_character(shop):
    http, *_ = shop
    account = {"email": "odd@example.org", "password": "broken letter \ud800"}
    for path, body in (("/api/signup", PROFILE | account), ("/api/login", account)):
        answer = http.post(path, content=json.dumps(body).encode(), headers={"Content-Type": "application/json"})
        assert answer.status_code == 200, path


def test_one_caller_cannot_keep_the_server_busy(monkeypatch):
    """Counted for the person, over /mcp and the API together, and for the address, whoever it says it is."""
    monkeypatch.setattr(auth.time, "time", lambda: 1_800_000_000.0)  # Or a new minute could begin in the middle.
    options = Settings(mcp_allowed_hosts="127.0.0.1:*", requests_per_minute=20, requests_per_minute_per_address=60)
    ask = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "view_cart", "arguments": {}}}
    with running_server(settings=options) as (http, _):
        def bearer():
            token = http.post("/api/eval/token", json=PROFILE).json()["token"]
            return {"Authorization": f"Bearer {token}", "Accept": "application/json"}

        busy, other = bearer(), bearer()
        answers = [http.post("/mcp", json=ask, headers=busy) for _ in range(15)] + [http.get("/api/cart", headers=busy) for _ in range(10)]
        assert [answer.status_code for answer in answers] == [200] * 20 + [429] * 5
        refused = http.post("/mcp", json=ask, headers=busy)
        assert refused.status_code == 429 and refused.headers["retry-after"] == "60"
        assert http.post("/mcp", json=ask, headers=other).status_code == 200
        codes = [http.post("/mcp", json=ask, headers={"Authorization": "Bearer made-up"}).status_code for _ in range(60)]
        assert set(codes) == {401, 429} and codes[-1] == 429
        assert http.get(f"/api/groups/{'x' * 22}").status_code == 429  # An address that needs no sign-in.
        assert http.get("/").status_code == 200
    with running_server(settings=options) as (http, _):
        assert http.post("/api/signup", json=PROFILE | {"email": "a@example.org", "password": "correct passphrase"}).status_code == 200
        assert [http.get("/api/profile").status_code for _ in range(22)] == [200] * 20 + [429] * 2


def test_an_app_cannot_fill_the_disk_by_registering(shop):
    http, sessions, *_ = shop
    answer = http.post("/register", json={"redirect_uris": ["https://x.example/cb"], "client_name": "n" * 5000,
                                          "scope": " ".join(["order", "openid", *("s" * 3000 for _ in range(15))])})
    assert answer.status_code == 201 and answer.json()["scope"] == "order offline_access openid"
    with sessions() as db:
        assert len(json.dumps(db.get(ConnectedApp, answer.json()["client_id"]).details)) < 600
    long = [f"https://x.example/{n}{'p' * 900}" for n in range(10)]
    assert http.post("/register", json={"redirect_uris": long}).status_code == 400


def test_searches_have_a_lower_limit_of_their_own(monkeypatch):
    monkeypatch.setattr(auth.time, "time", lambda: 1_800_000_000.0)
    with running_server(settings=Settings(mcp_allowed_hosts="127.0.0.1:*", searches_per_minute=2)) as (http, _):
        token = http.post("/api/eval/token", json=PROFILE).json()["token"]
        headers = {"Authorization": f"Bearer {token}", "Accept": "application/json"}
        ask = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "search_restaurants", "arguments": {"query": "dosa"}}}
        answers = [http.post("/mcp", json=ask, headers=headers).json()["result"] for _ in range(3)]
        assert [answer["isError"] for answer in answers] == [False, False, True] and "RATE_LIMITED" in answers[-1]["content"][0]["text"]
        assert http.get("/api/restaurants?query=dosa", headers=headers).status_code == 429
        assert http.get("/api/cart", headers=headers).status_code == 200


def test_a_request_nobody_honest_sends_is_refused_before_it_costs_anything(shop):
    http, *_ = shop
    big = ("{" + ",".join(f'"{n}":1' for n in range(20_000)) + "}").encode()
    for path in ("/api/eval/token", "/api/login", "/api/chat", "/mcp", "/register"):
        assert http.post(path, content=big, headers={"Content-Type": "application/json"}).status_code == 413, path
    many = http.post("/api/eval/token", json={str(n): 1 for n in range(3000)})
    assert many.status_code == 422 and len(many.json()["detail"]) == 20


def test_a_request_never_waits_for_a_second_connection_while_it_holds_one(shop):
    """40 at once from one person froze the site for 30 seconds. Every address is tried with room for one connection only."""
    http, _, asha, friend, ids, bodies = shop
    pool, most, cookies = http.app.state.sessions.kw["bind"].pool, [], dict(asha.http.cookies)
    event.listen(pool, "checkout", lambda *_: most.append(pool.checkedout()))
    for method, path in addresses():
        if path.startswith("/api/") and not path.endswith("/events"):
            most.clear()
            browser = friend if path.startswith("/api/groups/") else asha
            browser.send(method, path.format(**ids | {"friend_id": 0 if method == "DELETE" else ids["friend_id"]}),
                         None if method in ("GET", "DELETE") else bodies.get(path) if path != "/api/logout" else None,
                         **({"Origin": None} if path in ("/api/logout", "/api/mcp/token/revoke") else {}))
            assert max(most, default=0) <= 1, (method, path)
            asha.http.cookies = cookies  # Signing up answers with a new person's.


def test_a_person_follows_a_handful_of_orders_at_a_time(shop, monkeypatch):
    from app.api import commerce

    monkeypatch.setattr(commerce, "STREAMS_EACH", 1)
    ravi = Person(shop[0], "Ravi")
    ravi.send("POST", "/api/cart/items", {"dish_id": "D0001", "quantity": 1})
    bill = ravi.send("POST", "/api/orders/preview").json()
    order = ravi.send("POST", "/api/orders", {"confirmation_id": bill["confirmation_id"]}).json()["order_id"]
    with ravi.http.stream("GET", f"/api/orders/{order}/events") as first:
        lines = first.iter_lines()  # Kept, because throwing it away would end the stream.
        assert first.status_code == 200 and next(lines)
        assert ravi.http.get(f"/api/orders/{order}/events").status_code == 429


def test_a_limit_survives_another_callers_clean_up():
    """Everyone clears old rows away. A row that is being counted right now must not vanish under the counter."""
    with database() as url:
        engine = make_engine(url)
        with sessionmaker(engine).begin() as db:
            assert auth.allow_request(db, "slow", "login", 10)
            db.scalar(select(RateWindow)).last_seen = 0

        def clean_up():
            with sessionmaker(engine).begin() as other:
                auth.allow_request(other, "quick", "login", 10)

        cleaner = threading.Thread(target=clean_up)

        def meanwhile(_connection, _cursor, statement, *_):
            if statement.startswith("INSERT") and cleaner.ident is None and threading.current_thread() is not cleaner:
                cleaner.start()
                cleaner.join(1)  # It either finishes now, or waits until this transaction is over.

        event.listen(engine, "after_cursor_execute", meanwhile)
        try:
            with sessionmaker(engine).begin() as db:
                assert auth.allow_request(db, "slow", "login", 10)
            cleaner.join(10)
            with sessionmaker(engine)() as db:
                assert db.scalar(select(func.count()).select_from(RateWindow)) == 2
        finally:
            engine.dispose()


def test_two_callers_after_a_quiet_hour_do_not_block_each_other():
    """Each has touched its own old row, and then clears away old ones. On Postgres one of them got a deadlock."""
    with database() as url:
        engine = make_engine(url)
        if engine.dialect.name == "sqlite":
            engine.dispose()
            return  # One writer at a time, so nobody can meet.
        both, people = threading.Barrier(2, timeout=5), sessionmaker(engine)
        for name in ("one", "two"):
            with people.begin() as db:
                auth.allow_request(db, name, "login", 10)
        with people.begin() as db:
            db.execute(update(RateWindow).values(last_seen=0))

        def meet(_connection, _cursor, statement, *_):
            if statement.startswith("INSERT"):
                both.wait()

        event.listen(engine, "after_cursor_execute", meet)
        answers = []

        def come_back(name):
            with people.begin() as db:
                answers.append(auth.allow_request(db, name, "login", 10))

        threads = [threading.Thread(target=come_back, args=(name,)) for name in ("one", "two")]
        [thread.start() for thread in threads]
        [thread.join(10) for thread in threads]
        engine.dispose()
        assert answers == [True, True]


def test_nothing_but_the_page_itself_is_served(shop):
    http, *_ = shop
    for path in ("/.env", "/.git/config", "/js/api.js.map", "/app.css.map", "/config.py", "/js/..%2f..%2fconfig.py", "/%2e%2e/config.py",
                 "/uv.lock", "/data/dishes.json", "/deploy/genie.env"):
        assert http.get(path).status_code == 404, path
