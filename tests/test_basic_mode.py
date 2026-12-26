"""Ordering must survive a missing model and a used-up daily limit."""

from datetime import UTC, datetime

import pytest

from app.agent import store
from app.agent.llm import ModelUnavailable, Reply, ScriptedModel
from app.agent.store import DailyLimit, reserve_call
from app.config import Settings
from app.models import DailyCalls, User
from tests.test_genie import count_orders, data, run
from tests.test_transactions import sessions as sessions


class Down:
    def generate(self, system, messages, tools, reserve):
        reserve()
        raise ModelUnavailable


def test_order_from_search_to_yes_without_the_model(sessions):
    with sessions.begin() as db:
        db.get(User, 1).allergens = ["peanut"]
    cid, events = run(sessions, Down(), "something spicy under 300, no dairy")
    assert data(events, "error")[0]["code"] == "MODEL_UNAVAILABLE"
    assert "basic mode" in data(events, "error")[0]["message"]
    shown = [d for r in data(events, "tool_result")[-1]["result"]["restaurants"]
             for d in r["matching_dishes"]]
    assert shown and all(d["price"] <= 300 and d["spice_level"] >= 3 for d in shown)
    assert not any({"peanut", "dairy"} & set(d["allergens"]) for d in shown)
    _, picked = run(sessions, Down(), "add the second one", cid)
    assert data(picked, "preview") and count_orders(sessions) == 0
    _, placed = run(sessions, Down(), "yes", cid)
    assert data(placed, "order_status")[0]["status"] == "PLACED"
    _, tracked = run(sessions, Down(), "where is my order?")
    assert "placed" in data(tracked, "text")[0]["text"]
    _, cancelled = run(sessions, Down(), "cancel my order")
    assert data(cancelled, "order_status")[0]["status"] == "CANCELLED"


def test_emptying_the_cart_needs_a_plain_request(sessions):
    cid, _ = run(sessions, Down(), "something spicy under 300")
    run(sessions, Down(), "add 1", cid)
    for message in ("don't empty my cart", "is my cart empty?"):
        _, events = run(sessions, Down(), message, cid)
        assert not [c for c in data(events, "tool_call") if c["name"] == "clear_cart"]
    _, events = run(sessions, Down(), "empty my cart", cid)
    assert data(events, "cart")[-1]["items"] == [] and not data(events, "preview")


def test_vague_request_gets_one_question_then_suggestions(sessions):
    cid, first = run(sessions, Down(), "something nice")
    assert data(first, "text")[0]["text"].endswith("?")
    _, second = run(sessions, Down(), "anything", cid)
    assert "1. " in data(second, "text")[0]["text"]


def test_no_match_still_explains_and_suggests(sessions):
    _, events = run(sessions, Down(), "chinese food, I am allergic to soy")
    text = data(events, "text")[0]["text"]
    assert "I saved soy" in text and "75 with your allergens" in text and "Closest safe option" in text


def test_picked_dish_and_quantity_by_name(sessions):
    cid, _ = run(sessions, Down(), "masala dosa")
    _, events = run(sessions, Down(), "add two masala dosa", cid)
    assert data(events, "preview")[0]["cart"]["items"][0]["quantity"] == 2


def test_the_number_asked_for_survives_until_the_pick(sessions):
    cid, _ = run(sessions, Down(), "order 10 masala dosas under 400 for the office")
    _, events = run(sessions, Down(), "add the first one", cid)
    preview = data(events, "preview")[0]
    assert preview["cart"]["items"][0]["quantity"] == 10 and preview["total"] > 2000
    _, second = run(sessions, Down(), "yes", cid)
    assert data(second, "guardrail")[0]["code"] == "SECOND_CONFIRMATION_REQUIRED"
    assert count_orders(sessions) == 0


def test_one_person_cannot_use_up_the_shared_limit(sessions):
    settings = Settings(daily_model_calls_per_user=2, daily_model_call_limit=5)
    model = ScriptedModel([Reply(text="Hello.")] * 5)
    for _ in range(4):
        _, events = run(sessions, model, "hello", settings=settings)
    assert data(events, "error")[0]["code"] == "USER_DAILY_LIMIT"
    with sessions() as db:
        calls = {row.scope: row.calls for row in db.query(DailyCalls)}
    assert calls == {"all": 2, "user:1": 2}
    reserve_call(sessions, 5, ("user:2", 2))
    with pytest.raises(DailyLimit) as shared:
        reserve_call(sessions, 3, ("user:3", 2))
    assert not shared.value.personal
    with sessions() as db:
        assert {row.scope for row in db.query(DailyCalls)} == {"all", "user:1", "user:2"}


def test_the_daily_limit_starts_again_at_midnight_in_india(sessions, monkeypatch):
    def at(hour, minute):
        monkeypatch.setattr(store.common, "now", lambda: datetime(2026, 12, 26, hour, minute, tzinfo=UTC))

    at(18, 29)  # 11:59 PM in India
    reserve_call(sessions, 1)
    with pytest.raises(DailyLimit):
        reserve_call(sessions, 1)
    at(18, 31)
    reserve_call(sessions, 1)


def test_a_turn_that_runs_too_long_stops_calling_the_model(sessions, monkeypatch):
    monkeypatch.setattr("app.agent.loop.TURN_SECONDS", -1)
    model = ScriptedModel([])
    _, events = run(sessions, model, "masala dosa")
    assert data(events, "error")[0]["code"] == "MODEL_UNAVAILABLE" and not model.requests
    assert "Masala Dosa" in data(events, "text")[0]["text"]


def test_a_close_match_is_not_sold_as_the_dish_asked_for(sessions):
    _, events = run(sessions, Down(), "paneer biryani")
    reply = data(events, "text")[0]["text"]
    assert "matched biryani" in reply and "not the same thing" in reply and "ask" not in reply
