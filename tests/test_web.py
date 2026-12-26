"""The web page has no build step, so these checks read the files that are served."""

import json
import re
import shutil
import subprocess
from itertools import product
from pathlib import Path
from uuid import uuid4

import httpx
import pytest

from app.geo import CITY_CENTRES
from app.guardrails import KNOWN_ALLERGENS, diet_allows
from app.tools import TOOLS
from tests.live import running_server

WEB = Path(__file__).parents[1] / "app/web"
PAGES = {"/": WEB / "index.html", "/break/": WEB / "break/index.html", "/connect/": WEB / "connect/index.html", "/yes/": WEB / "yes/index.html",
         "/group/": WEB / "group/index.html"}
SCRIPTS = sorted(WEB.rglob("*.js"))
DISHES = json.loads((WEB.parents[1] / "data/dishes.json").read_text(encoding="utf-8"))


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


def test_the_table_on_the_front_page_is_the_real_menu():
    source = (WEB / "js/table.js").read_text(encoding="utf-8")
    table = json.loads(re.search(r"TABLE = (\[.*?\n\]);", source, re.S)[1])
    for name, kind, jain, allergens in table:
        served = [dish for dish in DISHES if re.sub(r"\s*\(.*\)$", "", dish["name"]) == name]
        assert served, name
        assert {(dish["veg_type"], dish["jain_friendly"], *dish["allergens"]) for dish in served} == {(kind, jain, *allergens)}


@pytest.mark.skipif(not shutil.which("node"), reason="needs Node to run the page's own rule")
def test_the_table_draws_the_same_rules_the_server_applies():
    """The front page repeats the diet and allergy rules to draw them. It may never show a dish the server would refuse."""
    script = f"""
      globalThis.document = {{ createElementNS: () => ({{ setAttribute() {{}}, append() {{}} }}) }};
      const {{ TABLE, conflict }} = await import("{(WEB / "js/table.js").as_uri()}");
      const out = [];
      for (const diet of ["veg", "eggetarian", "jain", "nonveg"])
        for (const allergen of {json.dumps(["", *sorted(KNOWN_ALLERGENS)])})
          for (const dish of TABLE) out.push([diet, allergen, dish, !conflict(dish, {{ diet, allergens: [allergen] }})]);
      console.log(JSON.stringify(out));"""
    answer = subprocess.run(["node", "--input-type=module", "-e", script], capture_output=True, text=True, timeout=20, check=True)
    drawn = json.loads(answer.stdout)
    assert len(drawn) == len(list(product(range(4), range(len(KNOWN_ALLERGENS) + 1), range(8))))
    for diet, allergen, (name, kind, jain, allergens), stays in drawn:
        assert stays == (diet_allows(diet, kind, jain) and allergen not in allergens), (diet, allergen, name)


# A page made of nothing, which refuses whatever is neither a word nor an element. A browser would print it: a list
# that is empty has the length 0, and "0" once stood on every bill.
BARE_PAGE = """
  class Element {
    constructor(tag) { this.tag = tag; this.parts = []; this.style = {}; }
    setAttribute() {}
    addEventListener() {}
    append(...parts) {
      for (const part of parts) if (typeof part !== "string" && !(part instanceof Element)) throw new Error(`<${this.tag}> prints ${part}`);
      this.parts.push(...parts);
    }
    get text() { return this.parts.map((part) => part.text ?? part).join(" "); }
  }
  globalThis.document = { createElement: (tag) => new Element(tag), createElementNS: (_, tag) => new Element(tag) };
  globalThis.matchMedia = () => ({ matches: true });
"""


@pytest.mark.skipif(not shutil.which("node"), reason="needs Node to run the page's own drawing code")
@pytest.mark.parametrize("allergens, dishes, says", [
    ([], ["D0001"], "No allergies to avoid"),
    (["peanut"], ["D0001"], "No peanuts"),
    (["kiwi"], ["D0001"], "Can’t check kiwi against the menu"),
    (["peanut", "kiwi"], ["D0001"], "No peanuts Can’t check kiwi against the menu"),
    ([], ["D0001"] * 7, "Above ₹2,000, so you’ll be asked twice"),
])
def test_bills_orders_and_dishes_are_drawn_from_words_only(http, allergens, dishes, says):
    origin = str(http.base_url).rstrip("/")
    with httpx.Client(base_url=origin, trust_env=False, headers={"Origin": origin}) as me:
        me.post("/api/signup", json={"email": f"{uuid4().hex}@example.com", "password": "a-long-test-password", "diet": "nonveg",
                                     "allergens": allergens, "city": "Bengaluru", "budget": 5000}).raise_for_status()
        for dish in dishes:
            me.post("/api/cart/items", json={"dish_id": dish}).raise_for_status()
        drawn = {"profile": me.get("/api/profile").json(), "found": me.get("/api/restaurants", params={"query": "dosa"}).json(),
                 "bill": me.post("/api/orders/preview").json()}
        placed = me.post("/api/orders", json={"confirmation_id": drawn["bill"]["confirmation_id"]}).json()
        if placed["status"] == "needs_second_confirmation":
            drawn["again"], placed = placed, me.post("/api/orders", json={"confirmation_id": placed["second_confirmation_id"]}).json()
        drawn["order"] = me.get(f"/api/orders/{placed['order_id']}").json()
    script = f"""{BARE_PAGE}
      const {{ billBody, bestFirst, dishRow, orderBody }} = await import("{(WEB / "js/draw.js").as_uri()}");
      const {{ h }} = await import("{(WEB / "js/dom.js").as_uri()}");
      const {{ profile, bill, again, order, found }} = {json.dumps(drawn)};
      const all = [h("div", {{}}, billBody(bill, profile)), h("div", {{}}, billBody(bill)), h("div", {{}}, orderBody(order)),
        ...bestFirst(found).map((dish, n) => dishRow(dish, n + 1, () => {{}}))];
      if (again) all.push(h("div", {{}}, billBody(again, profile)));
      console.log(JSON.stringify(all.map((element) => element.text)));"""
    answer = subprocess.run(["node", "--input-type=module", "-e", script], capture_output=True, text=True, timeout=20)
    assert not answer.returncode, answer.stderr
    bill, *others = (" ".join(text.split()) for text in json.loads(answer.stdout))
    assert says in bill and len(others) > 3
    assert not [text for text in (bill, *others) if re.search(r"undefined|null|NaN|\[object|\bfalse\b", text)]


def test_every_dish_on_the_menu_has_a_picture():
    drawn = set(re.findall(r'^  "([^"]+)": \(\) =>', (WEB / "js/plates.js").read_text(encoding="utf-8"), re.M))
    assert {re.sub(r"\s*\(.*\)$", "", dish["name"]) for dish in DISHES} == drawn


def test_the_front_page_shows_the_saved_proof():
    saved = json.loads((WEB / "break/proof.json").read_text())["shoppers"]
    page = PAGES["/"].read_text(encoding="utf-8")
    assert f"<h2>{saved['shoppers']:,} simulated shoppers" in page
    assert re.findall(r"<dd>([\d,]+) <span>of ([\d,]+)</span></dd>", page) == [
        (f"{saved['ordered_right']:,}", f"{saved['should_order']:,}"), (f"{saved['ordered_wrong']:,}", f"{saved['should_not']:,}")]


def test_fonts_come_from_this_server_with_their_licence(http):
    fonts = re.findall(r'url\("([^"]+)"\)', (WEB / "app.css").read_text())
    assert fonts
    for font in fonts:
        served = http.get(font)
        assert font.startswith("/fonts/") and served.content[:4] == b"wOF2", font
        assert served.headers["content-type"] == "font/woff2"
    assert "SIL Open Font License" in http.get("/fonts/OFL.txt").text


def jpeg_size(picture: bytes) -> tuple[int, int]:
    """Width and height from the first frame header."""
    at = 2
    while picture[at + 1] not in (0xC0, 0xC1, 0xC2):
        at += 2 + int.from_bytes(picture[at + 2:at + 4], "big")
    return int.from_bytes(picture[at + 7:at + 9], "big"), int.from_bytes(picture[at + 5:at + 7], "big")


@pytest.mark.parametrize("path", ["/", "/group/"])
def test_a_shared_link_has_a_picture(http, path):
    """Chat apps read these lines from the page itself, never run its script, and skip a heavy picture."""
    page = http.get(path).text
    address = re.search(r'property="og:image" content="https://genie\.aryangorde\.com(/[\w.-]+)"', page)[1]
    picture = http.get(address)
    assert picture.headers["content-type"] == "image/jpeg" and len(picture.content) < 300_000
    told = tuple(int(re.search(rf'property="og:image:{side}" content="(\d+)"', page)[1]) for side in ("width", "height"))
    assert jpeg_size(picture.content) == told
    assert 'property="og:title"' in page and 'property="og:description"' in page


def test_the_home_screen_icon_and_name(http):
    app = http.get("/app.webmanifest")
    assert app.headers["content-type"] == "application/manifest+json"
    assert app.json()["start_url"] == "/"
    for icon in app.json()["icons"]:
        assert http.get(icon["src"]).headers["content-type"] == icon["type"]


def test_the_page_makes_room_for_a_phones_keyboard():
    page = PAGES["/"].read_text(encoding="utf-8")
    assert "interactive-widget=resizes-content" in page
