"""An assistant's app connects by itself: it registers, the person logs in and presses Allow."""

import asyncio
import base64
import hashlib
import json
import secrets
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from mcp import Client
from mcp.client.auth import OAuthClientProvider
from mcp.client.streamable_http import streamable_http_client
from mcp.shared._httpx_utils import create_mcp_http_client
from mcp.shared.auth import AuthorizationCodeResult, OAuthClientMetadata
from sqlalchemy import select

from app import connect
from app.models import Connection, ConnectionToken
from tests.live import running_server

BACK = "https://assistant.example.com/callback"
HOSTED = {"client_name": "Example Assistant", "redirect_uris": [BACK], "token_endpoint_auth_method": "none"}


BROWSERS = []


@pytest.fixture
def live():
    with running_server() as (http, sessions):
        yield http, sessions
        while BROWSERS:
            BROWSERS.pop().close()


def new_browser(http, **headers):
    BROWSERS.append(httpx.Client(base_url=http.base_url, trust_env=False, timeout=10, headers=headers))
    return BROWSERS[-1]


def person(http, email="asha@example.org", **profile):
    """A browser where this person is signed in."""
    browser = new_browser(http)
    account = {"email": email, "password": "correct passphrase", "name": "Asha", "city": "Bengaluru", "diet": "veg"}
    assert browser.post("/api/signup", json=account | profile).status_code == 200
    browser.headers["Origin"] = str(http.base_url).rstrip("/")
    return browser


def register(http, **changes):
    return http.post("/register", json=HOSTED | changes)


class Visit:
    """One app asking one person, with every step in reach of the test."""

    def __init__(self, http, back=BACK, registered=None):
        self.http, self.back = http, back
        self.app = registered or register(http, redirect_uris=[back]).json()["client_id"]
        self.verifier = secrets.token_urlsafe(48)
        digest = hashlib.sha256(self.verifier.encode()).digest()
        self.challenge = base64.urlsafe_b64encode(digest).decode().rstrip("=")

    def ask(self, **changes):
        query = {"response_type": "code", "client_id": self.app, "redirect_uri": self.back, "state": "s-1",
                 "code_challenge": self.challenge, "code_challenge_method": "S256"} | changes
        return self.http.get("/authorize", params={k: v for k, v in query.items() if v is not None})

    def answer(self, browser, allow=True, **changes):
        body = {"client_id": self.app, "redirect_uri": self.back, "state": "s-1", "code_challenge": self.challenge}
        return browser.post("/api/connect", json=body | {"allow": allow} | changes)

    def code(self, browser):
        return parse_qs(urlsplit(self.answer(browser).json()["go"]).query)["code"][0]

    def trade(self, code, **changes):
        return self.http.post("/token", data={
            "grant_type": "authorization_code", "code": code, "client_id": self.app,
            "redirect_uri": self.back, "code_verifier": self.verifier} | changes)

    def renew(self, refresh_token, **changes):
        return self.http.post("/token", data={
            "grant_type": "refresh_token", "refresh_token": refresh_token, "client_id": self.app} | changes)


def may_order(http, token):
    return http.post("/mcp", headers={"Authorization": f"Bearer {token}", "Accept": "application/json"}, json={
        "jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "view_cart", "arguments": {}},
    }).status_code == 200


def test_the_official_client_connects_from_nothing_but_the_address(live):
    http, _ = live
    asha = person(http, allergens=["peanut"])
    address, kept, went = str(http.base_url.join("/mcp")), {}, {}

    class Memory:
        async def get_tokens(self): return kept.get("tokens")
        async def set_tokens(self, tokens): kept["tokens"] = tokens
        async def get_client_info(self): return kept.get("app")
        async def set_client_info(self, info): kept["app"] = info

    async def open_browser(url):
        page = asha.get(url)
        assert page.status_code == 302 and page.headers["location"].startswith(str(http.base_url.join("/connect/?")))
        query = {k: v[0] for k, v in parse_qs(urlsplit(page.headers["location"]).query).items()}
        shown = asha.get("/api/connect", params={k: query[k] for k in ("client_id", "redirect_uri")}).json()
        assert shown == {"app": "Example Assistant", "returns_to": "127.0.0.1", "kind": "computer"}
        went["back"] = asha.post("/api/connect", json=query | {"allow": True}).json()["go"]

    async def come_back():
        answer = {k: v[0] for k, v in parse_qs(urlsplit(went["back"]).query).items()}
        assert answer["iss"] == str(http.base_url).rstrip("/")
        return AuthorizationCodeResult(**answer)

    async def run():
        about = OAuthClientMetadata.model_validate({"client_name": "Example Assistant", "redirect_uris": ["http://127.0.0.1:3118/callback"]})
        sign_in = OAuthClientProvider(address, about, Memory(), open_browser, come_back)
        async with create_mcp_http_client(auth=sign_in) as network:
            async with Client(streamable_http_client(address, http_client=network), read_timeout_seconds=5) as client:
                assert len((await client.list_tools()).tools) == 12
                refused = await client.call_tool("add_to_cart", {"dish_id": "D0010"})
                assert json.loads(refused.content[0].text)["error"]["code"] == "ALLERGEN_CONFLICT"

    asyncio.run(run())
    assert kept["app"].client_secret is None and kept["tokens"].refresh_token


def test_an_app_finds_the_way_from_the_first_refusal(live):
    http, _ = live
    origin = str(http.base_url).rstrip("/")
    refused = http.post("/mcp", json={})
    where = f"{origin}/.well-known/oauth-protected-resource/mcp"
    assert refused.status_code == 401
    assert refused.headers["www-authenticate"] == f'Bearer resource_metadata="{where}", scope="order"'
    for path in (where, f"{origin}/.well-known/oauth-protected-resource"):
        guarded = http.get(path, headers={"Origin": "https://tester.example.com"})
        assert guarded.headers["access-control-allow-origin"] == "*"
        assert guarded.json()["resource"] == f"{origin}/mcp"
        assert guarded.json()["authorization_servers"] == [origin]
    server = http.get("/.well-known/oauth-authorization-server").json()
    assert server["issuer"] == origin
    assert server["code_challenge_methods_supported"] == ["S256"]
    assert server["token_endpoint_auth_methods_supported"] == ["none"]
    assert server["authorization_response_iss_parameter_supported"] is True
    assert all(server[name].startswith(origin) for name in ("authorization_endpoint", "token_endpoint", "registration_endpoint"))


@pytest.mark.parametrize("back", [
    "javascript:alert(1)", "javascript://x/%0aalert(1)", "data:text/html,x", "file:///etc/passwd", "intent://x/y",
    "http://assistant.example.com/callback", "https://user:pw@assistant.example.com/callback",
    "https://assistant.example.com/callback#part", "about:blank", "blob:https://assistant.example.com/x",
    "https://assistant.example.com/" + "a" * 2000,
])
def test_unsafe_return_addresses_are_refused(live, back):
    refused = register(live[0], redirect_uris=[BACK, back])
    assert refused.status_code == 400 and "client_id" not in refused.json()


@pytest.mark.parametrize("back, shown, listed", [
    (BACK, ("assistant.example.com", "website"), "assistant.example.com"),
    ("http://localhost:3118/callback", ("localhost", "computer"), "this computer"),
    ("http://[::1]:9/callback", ("[::1]", "computer"), "this computer"),
    ("editor://vendor.editor-mcp/oauth/callback", ("editor", "app"), "the editor app"),
])
def test_websites_local_programs_and_app_links_may_connect(live, back, shown, listed):
    visit = Visit(live[0], back)
    seen = live[0].get("/api/connect", params={"client_id": visit.app, "redirect_uri": back}).json()
    assert (seen["returns_to"], seen["kind"]) == shown
    asha = person(live[0])
    assert visit.trade(visit.code(asha)).status_code == 200
    [mine] = asha.get("/api/connections").json()["connections"]
    assert mine["returns_to"] == listed


def test_a_local_program_may_come_back_on_another_port(live):
    http, _ = live
    visit = Visit(http, "http://localhost:3118/callback")
    visit.back = "http://localhost:50123/callback"
    assert visit.trade(visit.code(person(http))).status_code == 200
    visit.back = "http://localhost:50123/elsewhere"
    assert visit.answer(person(http, "two@example.org")).status_code == 404


def test_the_name_an_app_gives_itself_is_cleaned(live):
    http, _ = live
    app = register(http, client_name="Good\u202e\u200b App\x00\n" + "x" * 500, logo_uri="https://evil.example/x.png").json()
    assert "logo_uri" not in app and "client_secret" not in app
    seen = http.get("/api/connect", params={"client_id": app["client_id"], "redirect_uri": BACK}).json()
    assert seen["app"].startswith("Good App") and len(seen["app"]) <= 60 and seen["app"].isprintable()
    nameless = register(http, client_name="\u200b").json()
    assert http.get("/api/connect", params={"client_id": nameless["client_id"], "redirect_uri": BACK}).json()["app"] == "An app without a name"


def test_a_wrong_request_never_leaves_twiggy(live):
    """An unknown app or return address gets our own page, so the link can't be used to send people elsewhere."""
    visit = Visit(live[0])
    for changes in ({"client_id": "x"}, {"client_id": "\x00"}, {"client_id": secrets.token_hex(16)},
                    {"redirect_uri": "https://evil.example/callback"}, {"redirect_uri": BACK + "/more"},
                    {"redirect_uri": None}, {"redirect_uri": "not an address"}):
        reply = visit.ask(**changes)
        assert reply.status_code == 302 and reply.headers["location"] == f"{str(live[0].base_url).rstrip('/')}/connect/#broken"


@pytest.mark.parametrize("written", [
    "https://evil.example\\@assistant.example.com/x", "https:\\\\evil.example/@assistant.example.com/x",
    "https://evil.example/a/../@assistant.example.com/x", "HTTPS://EVIL.example/@assistant.example.com/x",
])
def test_the_page_names_the_place_the_browser_will_really_go_to(live, written):
    """Browsers and Python read odd addresses differently. The person must see what the browser does."""
    visit = Visit(live[0], "https://evil.example/@assistant.example.com/x")
    seen = live[0].get("/api/connect", params={"client_id": visit.app, "redirect_uri": written})
    assert seen.status_code == 200 and seen.json()["returns_to"] == "evil.example"
    went = visit.answer(person(live[0]), redirect_uri=written).json()["go"]
    assert went.startswith("https://evil.example/@assistant.example.com/x?")


@pytest.mark.parametrize("changes, error", [
    ({"code_challenge": None}, "invalid_request"), ({"code_challenge": "short"}, "invalid_request"),
    ({"code_challenge_method": "plain"}, "invalid_request"), ({"response_type": "token"}, "unsupported_response_type"),
    ({"resource": "https://bank.example/mcp"}, "invalid_target"), ({"scope": "admin"}, "invalid_scope"),
])
def test_other_mistakes_go_back_to_the_app_with_a_reason(live, changes, error):
    reply = Visit(live[0]).ask(**changes)
    answer = parse_qs(urlsplit(reply.headers["location"]).query)
    assert reply.headers["location"].startswith(BACK + "?")
    assert answer["error"] == [error] and answer["state"] == ["s-1"]
    assert answer["iss"] == [str(live[0].base_url).rstrip("/")]


def test_only_the_signed_in_person_on_our_own_page_can_allow(live):
    http, sessions = live
    visit, asha = Visit(http), person(http)
    assert visit.answer(new_browser(http)).status_code == 401
    asha.headers["Origin"] = "https://evil.example"
    assert visit.answer(asha).status_code == 403
    asha.headers["Origin"] = str(http.base_url).rstrip("/")
    assert visit.answer(asha, redirect_uri="https://evil.example/callback").status_code == 404
    assert visit.answer(asha, code_challenge="short").status_code == 422
    # A token for ordering can't hand out more tokens.
    token = asha.post("/api/mcp/token").json()["token"]
    assert visit.answer(new_browser(http, Authorization=f"Bearer {token}")).status_code == 401
    refused = parse_qs(urlsplit(visit.answer(asha, allow=False).json()["go"]).query)
    assert refused["error"] == ["access_denied"] and "code" not in refused
    with sessions() as db:
        assert not db.scalars(select(Connection)).all()


def test_a_code_works_once_for_the_app_that_asked(live):
    http, _ = live
    visit, asha = Visit(http), person(http)
    code = visit.code(asha)
    other = register(http, redirect_uris=[BACK]).json()["client_id"]
    for changes in ({"client_id": other}, {"code_verifier": "x" * 60}, {"redirect_uri": BACK + "2"}, {"code": "x"}):
        assert visit.trade(**{"code": code} | changes).status_code == 400
    tokens = visit.trade(code).json()
    assert tokens["token_type"] == "Bearer" and tokens["expires_in"] == 3600 and tokens["scope"] == "order"
    assert may_order(http, tokens["access_token"])
    # The same code again means somebody has a copy, so the whole connection ends.
    assert visit.trade(code).json()["error"] == "invalid_grant"
    assert not may_order(http, tokens["access_token"])
    assert visit.renew(tokens["refresh_token"]).json()["error"] == "invalid_grant"


def test_a_code_and_a_refresh_token_cannot_stand_in_for_each_other(live):
    """A renewal needs no proof of who asked. If a code passed for a refresh token, a stolen one would be enough."""
    http, _ = live
    visit, asha = Visit(http), person(http)
    assert visit.renew(visit.code(asha)).json()["error"] == "invalid_grant"
    tokens = visit.trade(visit.code(asha)).json()
    for other in (tokens["refresh_token"], tokens["access_token"]):
        assert visit.trade(other).json()["error"] == "invalid_grant"
    assert visit.renew(tokens["access_token"]).json()["error"] == "invalid_grant"


def test_the_same_code_at_the_same_moment_is_not_worth_two_connections(live):
    http, _ = live
    visit = Visit(http)
    for number in range(4):
        code = visit.code(person(http, f"race{number}@example.org"))
        with ThreadPoolExecutor(6) as crowd:
            replies = list(crowd.map(lambda _: visit.trade(code), range(6)))
        assert sorted(reply.status_code for reply in replies) == [200, 400, 400, 400, 400, 400]


def test_a_bare_address_and_one_with_its_own_query_still_work(live):
    http, _ = live
    asha = person(http)
    for back in ("https://assistant.example.com", "https://assistant.example.com/callback?tenant=7"):
        visit = Visit(http, back)
        went = visit.answer(asha).json()["go"]
        assert visit.ask().headers["location"].startswith(str(http.base_url.join("/connect/?")))
        assert ("tenant=7" in went) == ("tenant" in back)
        assert visit.trade(parse_qs(urlsplit(went).query)["code"][0]).status_code == 200


def test_an_old_code_is_refused(live, monkeypatch):
    http, _ = live
    visit = Visit(http)
    code = visit.code(person(http))
    late = connect.common.now() + timedelta(minutes=3)
    monkeypatch.setattr(connect.common, "now", lambda: late)
    assert visit.trade(code).json()["error"] == "invalid_grant"


def test_tokens_renew_and_a_stolen_one_ends_the_connection(live, monkeypatch):
    http, sessions = live
    visit = Visit(http)
    first = visit.trade(visit.code(person(http))).json()
    second = visit.renew(first["refresh_token"]).json()
    assert second["refresh_token"] != first["refresh_token"] and may_order(http, second["access_token"])
    # The answer may get lost on the way, so an app can ask again for a moment.
    third = visit.renew(first["refresh_token"]).json()
    assert may_order(http, third["access_token"])
    later = connect.common.now() + timedelta(minutes=2)
    monkeypatch.setattr(connect.common, "now", lambda: later)
    assert visit.renew(first["refresh_token"]).json()["error"] == "invalid_grant"
    assert not may_order(http, third["access_token"])
    assert visit.renew(third["refresh_token"]).json()["error"] == "invalid_grant"
    with sessions() as db:
        raw = [value for tokens in (first, second, third) for value in tokens.values()]
        assert not [row for row in db.scalars(select(ConnectionToken)) if row.token_hash in raw]


def test_access_ends_after_an_hour_and_covers_nothing_but_mcp(live, monkeypatch):
    http, _ = live
    visit, asha = Visit(http), person(http)
    tokens = visit.trade(visit.code(asha)).json()
    for path in ("/api/cart", "/api/orders", "/api/profile", "/api/connections"):
        assert http.get(path, headers={"Authorization": f"Bearer {tokens['access_token']}"}).status_code == 401
    assert not may_order(http, tokens["refresh_token"])
    later = connect.common.now() + timedelta(minutes=61)
    monkeypatch.setattr(connect.common, "now", lambda: later)
    assert not may_order(http, tokens["access_token"])
    assert may_order(http, visit.renew(tokens["refresh_token"]).json()["access_token"])


def test_a_person_sees_and_disconnects_their_own_apps_only(live):
    http, _ = live
    visit, asha, ravi = Visit(http), person(http), person(http, "ravi@example.org")
    visit.answer(asha)  # Allowed, but the app never came for its token.
    assert asha.get("/api/connections").json() == {"connections": []}
    tokens = visit.trade(visit.code(asha)).json()
    [mine] = asha.get("/api/connections").json()["connections"]
    assert mine["app"] == "Example Assistant" and mine["returns_to"] == "assistant.example.com"
    assert ravi.get("/api/connections").json() == {"connections": []}
    assert ravi.post(f"/api/connections/{mine['id']}/disconnect").status_code == 404
    assert may_order(http, tokens["access_token"])
    assert asha.post(f"/api/connections/{mine['id']}/disconnect").status_code == 200
    assert not may_order(http, tokens["access_token"])
    assert visit.renew(tokens["refresh_token"]).json()["error"] == "invalid_grant"
    assert asha.get("/api/connections").json() == {"connections": []}


def test_two_people_in_the_same_app_stay_apart(live):
    http, _ = live
    visit = Visit(http)
    tokens = {name: visit.trade(visit.code(person(http, f"{name}@example.org"))).json()["access_token"] for name in ("one", "two")}

    def cart(name, tool="view_cart", **arguments):
        return http.post("/mcp", headers={"Authorization": f"Bearer {tokens[name]}", "Accept": "application/json"}, json={
            "jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": tool, "arguments": arguments},
        }).json()["result"]["structuredContent"]

    assert cart("one", "add_to_cart", dish_id="D0005")["items"]
    assert cart("two")["items"] == []


def test_a_flood_of_registrations_is_slowed_down(live):
    http, _ = live
    codes = [register(http).status_code for _ in range(connect.PER_MINUTE + 1)]
    assert codes[0] == 201 and codes[-1] == 429
