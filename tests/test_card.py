"""The cards an assistant's app shows. The app decides whether to show them, so the text answer must do without."""

import asyncio
import re
import shutil
import subprocess

import pytest
from mcp import MCPError

from app import card
from app.config import Settings
from tests.live import running_server
from tests.test_mcp import YES, answers, call, connect, eval_token, shopper_token

MIME = "text/html;profile=mcp-app"
WITH_CARD = {"search_restaurants", "preview_order", "place_order", "track_order", "cancel_order"}


@pytest.fixture(scope="module")
def live():
    with running_server() as server:
        yield server


@pytest.mark.parametrize("mode", ["auto", "legacy"])
def test_an_app_finds_the_card_behind_a_tool(live, mode):
    http, _ = live

    async def run():
        async with connect(http, eval_token(http), mode=mode) as client:
            tools = (await client.list_tools()).tools
            assert {tool.name for tool in tools if (tool.meta or {}).get("ui")} == WITH_CARD
            places = {tool.meta["ui"]["resourceUri"] for tool in tools if tool.name in WITH_CARD}
            assert places == {tool.meta["ui/resourceUri"] for tool in tools if tool.name in WITH_CARD}
            [place] = places
            assert [(item.uri, item.mime_type) for item in (await client.list_resources()).resources] == [(place, MIME)]
            [page] = (await client.read_resource(place)).contents
            assert page.uri == place and page.mime_type == MIME and page.text.startswith("<!doctype html>")
            with pytest.raises(MCPError):
                await client.read_resource("ui://twiggy/../../etc/passwd")

    asyncio.run(run())


def test_the_card_needs_a_token_like_everything_else(live):
    http, _ = live
    asked = {"jsonrpc": "2.0", "id": 1, "method": "resources/read", "params": {"uri": card.ADDRESS}}
    assert http.post("/mcp", json=asked, headers={"Host": "twiggy.example.org"}).status_code == 401


def test_the_card_loads_nothing_from_anywhere():
    """Its frame has no network, so one missing piece would leave an empty box in somebody's chat."""
    page = card.html()
    assert page.count("<script") == page.count("</script") == 1
    assert not re.search(r"\b(?:src|href)=|@import|url\(|\bfetch\(|^\s*(?:import|export)\b", page, re.M)
    assert set(re.findall(r"https?://[^\s\"'`]+", page)) == {"http://www.w3.org/2000/svg"}
    known = set()
    for taken, made in re.findall(r"= modules\.(\w+);|^modules\.(\w+) =", page, re.M):
        assert not taken or taken in known, f"{taken} is used before it is written"
        known.add(made)


@pytest.mark.skipif(not shutil.which("node"), reason="needs Node to read JavaScript")
def test_the_cards_script_is_valid(tmp_path):
    script = tmp_path / "card.mjs"
    script.write_text(re.search(r'<script type="module">\n(.*)</script>', card.html(), re.S)[1], encoding="utf-8")
    done = subprocess.run(["node", "--check", str(script)], capture_output=True, text=True, timeout=20)
    assert done.returncode == 0, done.stderr


def test_the_card_cannot_order():
    """A click in the card reaches the server like a call by the assistant, so it may only read."""
    page = card.html()
    assert re.findall(r'"tools/call", \{ name: "(\w+)"', page) == ["track_order"]
    assert page.count("tools/call") == 1 and "place_order" not in page and "confirmation_id:" not in page


def test_the_card_puts_no_restaurant_text_in_the_shoppers_mouth():
    """What the card says in the chat counts as the person's own words, so it holds an id and never a name."""
    script = (card.WEB / "card/card.js").read_text(encoding="utf-8")
    assert re.findall(r"\bsay\(`([^`]*)`", script) == ["Add dish ${dish.id} to my cart."]
    assert "source !== window.parent" in script  # Only the app that shows the card is listened to.


def test_only_a_person_without_the_dialog_gets_the_button_to_their_bill(live):
    """The button opens the same page as the link in the message. Everybody else says yes somewhere else."""
    http, _ = live

    async def bill(token, **options):
        async with connect(http, token, **options) as client:
            await call(client, "add_to_cart", dish_id="D0005")
            reply = await client.call_tool("preview_order", {})
            return (reply.meta or {}).get("twiggy/approve_at"), reply.structured_content

    async def run():
        link, shown = await bill(shopper_token(live), mode="legacy")
        assert link.endswith(f"/yes/#{shown['confirmation_id']}") and link in shown["message_for_user"]
        for token, options in ((eval_token(http), {}), (shopper_token(live), {"elicitation_callback": answers([], YES)})):
            link, shown = await bill(token, **options)
            assert link is None and "/yes/" not in shown["message_for_user"]

    asyncio.run(run())


def test_an_app_can_show_twiggys_name_and_picture():
    settings = Settings(mcp_allowed_hosts="127.0.0.1:*,twiggy.example.org", public_url="https://twiggy.example.org")
    with running_server(settings=settings) as (http, _):
        async def run():
            async with connect(http, eval_token(http), mode="legacy") as client:
                about = client.server_info
                assert about.title == "Twiggy Genie" and str(about.website_url) == settings.public_url
                for icon in about.icons:
                    path = icon.src.removeprefix(settings.public_url)
                    assert path != icon.src and http.get(path).headers["content-type"] == icon.mime_type

        asyncio.run(run())
