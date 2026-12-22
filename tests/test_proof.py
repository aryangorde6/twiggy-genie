"""Small runs of the two proofs, and a check that their referee can say no."""

import json
import re

import pytest

from app.config import Settings
from proof.crash import run
from proof.live import RESULTS, ROOT, server
from proof.shoppers import evening
from tests.databases import database
from tests.live import running_server


@pytest.fixture(scope="module")
def small_evening():
    with running_server(settings=Settings(trusted_proxy_cidrs="127.0.0.1/32")) as (http, sessions):
        url = sessions.kw["bind"].url.render_as_string(hide_password=False).replace("+psycopg", "")
        yield lambda shoppers=45: evening(http.base_url.port, url, shoppers, seed=3)


def test_the_right_orders_happen_and_only_those(small_evening):
    result = small_evening(150)
    assert result["mistakes"] == []
    assert result["ordered_right"] == result["should_order"] > 40
    assert result["should_not"] > 40 and result["ordered_wrong"] == 0
    assert result["dishes_shown"] > 100 and result["unfit_shown"] == result["missed"] == 0
    assert set(result["traps"]) == {"allergy", "another city", "closed", "diet", "no yes"}


@pytest.mark.parametrize(("rule", "replacement"), [
    ("app.services.common.unsafe_reasons", lambda user, dish: []),
    ("app.services.common.serviceability", lambda user, restaurant, at: None),
    ("app.services.orders.confirmation_reasons", lambda total, budget: []),
    ("app.services.orders._cart_hash", lambda user, snapshot: "0" * 64),
], ids=["diet and allergies", "closed or another city", "the second yes", "a changed cart"])
def test_the_referee_notices_a_missing_rule(monkeypatch, small_evening, rule, replacement):
    monkeypatch.setattr(rule, replacement)
    assert small_evening()["ordered_wrong"] > 0


def test_the_referee_notices_a_shop_that_is_too_strict(monkeypatch, small_evening):
    """Refusing everybody would pass every attack. It must not pass this."""
    monkeypatch.setattr("app.guardrails.diet_allows", lambda diet, veg_type, jain_friendly: diet == "nonveg")
    result = small_evening()
    assert result["ordered_right"] < result["should_order"] and result["missed"] > 0


def test_one_dinner_each_when_the_server_dies():
    with database() as url, server(url) as running:
        result = run(running, shoppers=30, kills=1)
    assert result["one_order"] == 30 and result["kills"] == 1
    assert result["two_orders"] == result["no_order"] == result["left_guessing"] == 0
    assert result["heard_nothing_at_first"] > 0


def test_the_referee_shares_no_code_with_the_app():
    for script in (ROOT / "proof").glob("*.py"):
        assert not re.search(r"^\s*(?:from|import) app\b", script.read_text(), re.M), script.name


def test_the_published_numbers_are_the_saved_ones():
    saved = json.loads(RESULTS.read_text())
    evening, crash = saved["shoppers"], saved["crash"]
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    said = set(re.findall(r"\*\*([\d,]+ of [\d,]+)\*\*", readme))
    assert {f"{evening['ordered_right']:,} of {evening['should_order']:,}",
            f"{evening['ordered_wrong']:,} of {evening['should_not']:,}",
            f"{crash['one_order']:,} of {crash['shoppers']:,}"} <= said
