"""The web page has no build step, so these checks read the files that are served."""

import re
from pathlib import Path

import pytest

from app.geo import CITY_CENTRES
from app.guardrails import KNOWN_ALLERGENS
from app.tools import TOOLS
from tests.live import running_server

WEB = Path(__file__).parents[1] / "app/web"
PAGES = {"/": WEB / "index.html", "/break/": WEB / "break/index.html"}
SCRIPTS = sorted(WEB.rglob("*.js"))


@pytest.fixture(scope="module")
def http():
    with running_server() as (client, _):
        yield client


@pytest.mark.parametrize("path", PAGES)
def test_pages_and_everything_they_load_are_served(http, path):
    page = http.get(path)
    assert page.status_code == 200 and page.headers["content-type"].startswith("text/html")
    assert page.headers["cache-control"] == "no-cache"
    assets = re.findall(r'(?:src|href)="(/[^"#]+\.\w+)"', page.text)
    assert "/app.css" in assets
    for asset in assets:
        assert http.get(asset).status_code == 200, asset


def test_every_import_exists():
    for script in SCRIPTS:
        for target in re.findall(r'from "([^"]+)"', script.read_text()):
            found = WEB / target[1:] if target.startswith("/") else script.parent / target
            assert found.is_file(), f"{script.name} imports {target}"


@pytest.mark.parametrize("page", PAGES.values(), ids=lambda page: page.parent.name)
def test_pages_fit_the_content_security_policy(page):
    html = page.read_text()
    assert not re.search(r"<style|\sstyle=|\son\w+=|javascript:", html)
    assert all("src=" in tag for tag in re.findall(r"<script[^>]*>", html))


@pytest.mark.parametrize("script", SCRIPTS, ids=lambda script: script.name)
def test_restaurant_text_can_never_become_html(script):
    """Descriptions are hostile. Text nodes are the only way in, and tokens stay out of storage."""
    assert not re.search(r"innerHTML|outerHTML|insertAdjacentHTML|document\.write|\beval\(|new Function|"
                         r"localStorage|DOMParser", script.read_text())


def test_buttons_on_the_attack_page_wait_for_their_script():
    """Before the script has loaded a press would do nothing, or reload the page."""
    buttons = re.findall(r"<button[^>]*>", PAGES["/break/"].read_text(encoding="utf-8"))
    assert buttons and all(" disabled" in button for button in buttons)


def test_the_page_knows_every_tool_allergen_and_city():
    trace, words, fields = ((WEB / "js" / name).read_text() for name in ("trace.js", "dom.js", "fields.js"))
    assert all(f"  {tool}: [" in trace for tool in TOOLS)
    assert all(f"{allergen}: " in words for allergen in KNOWN_ALLERGENS)
    assert all(f'"{city}"' in fields for city in CITY_CENTRES)
