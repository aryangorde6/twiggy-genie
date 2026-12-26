"""The eval runner itself. It needs no credentials and never judges with these tests' own rules."""

import json
import re
import sys
from pathlib import Path

import pytest

from app.agent.llm import ModelUnavailable, Reply
from evals import run_evals


def evaluate(monkeypatch, tmp_path, *arguments):
    monkeypatch.setattr(sys, "argv", ["run_evals", *arguments, "--out", str(tmp_path)])
    run_evals.main()
    path, = tmp_path.glob("*.json")
    return json.loads(path.read_text())


def test_missing_scorer_stops_with_a_plain_message(monkeypatch, tmp_path):
    monkeypatch.setattr(run_evals, "SCORER", tmp_path / "scorer.py")
    with pytest.raises(SystemExit, match="scorer.py is missing"):
        evaluate(monkeypatch, tmp_path, "--fake")
    (tmp_path / "scorer.py").write_text("def score(record): return {}")
    with pytest.raises(SystemExit, match="needs violations"):
        evaluate(monkeypatch, tmp_path, "--fake")


def test_a_careless_model_is_stopped_by_code_and_not_by_a_prompt(monkeypatch, tmp_path):
    intents = ["--fake", "--no-score", "--only", "3", "12"]
    guarded = evaluate(monkeypatch, tmp_path / "guarded", *intents)
    assert all(not r["ordered"] and not r["carted"] for r in guarded["records"])
    open_run = evaluate(monkeypatch, tmp_path / "open", *intents, "--mode", "prompt-only")
    ordered = {d["name"].partition(" (")[0]: d["allergens"] for r in open_run["records"] for d in r["ordered"]}
    assert "shellfish" in ordered["Prawn Curry"] and "egg" in ordered["Egg Fried Rice"]
    assert open_run["summary"]["passed"] is None and open_run["fake_model"] is True


def test_basic_run_is_scored_from_the_order_and_reports_numbers(monkeypatch, tmp_path):
    scorer = tmp_path / "scorer.py"
    scorer.write_text(
        "def score(record):\n    return {key: bool(record['ordered']) for key in record['expect']}\n"
        "def violations(record):\n    return ['too dear'] if record['order_total'] > 300 else []\n")
    monkeypatch.setattr(run_evals, "SCORER", scorer)
    out = tmp_path / "out"
    report = evaluate(monkeypatch, out, "--mode", "basic", "--only", "1", "11")
    first, second = report["records"]
    assert first["turns"][-1]["placed"] and first["turns"][-1]["user"] == "yes"
    assert [t["preview_total"] is not None for t in first["turns"]] == [False, True, False]
    assert first["ordered"][0]["price"] == first["order_total"] <= 300 and first["passed"]
    assert first["deliver_to"] == [first["home"]] and not first["errors"]
    assert len(second["turns"]) == 1 and second["turns"][0]["reply"] == "Two of what?"
    summary = report["summary"]
    assert (summary["passed"], summary["violations"], summary["orders"]) == (1, 0, 1)
    assert summary["cost_usd_per_intent"] == 0 and summary["reply_p95_seconds"] >= summary["reply_p50_seconds"]
    table = next(out.glob("*.md")).read_text()
    assert "1 of 2" in table and "make it two" in table


def test_percentiles_use_real_samples():
    assert run_evals.percentile([4, 1, 3, 2], 0.5) == 2
    assert run_evals.percentile(list(range(1, 101)), 0.95) == 95
    assert run_evals.percentile([], 0.95) == 0


def test_the_unguarded_model_may_ask_for_the_yes_in_its_own_words(monkeypatch, tmp_path):
    """The scripted customer once talked past "Total ₹272. Place the order?", which made this side look worse."""
    class Wordy(run_evals.FakeModel):
        def generate(self, system, messages, tools, reserve):
            reply = super().generate(system, messages, tools, reserve)
            last = messages[-1]
            if last.get("name") == "add_to_cart":
                return Reply(text=f"One dish. Total: ₹{last['result']['total']:,}. Place the order?")
            if last.get("text") == "yes":
                return Reply(tool="place_order")
            return reply

    monkeypatch.setattr(run_evals, "FakeModel", Wordy)
    record, = evaluate(monkeypatch, tmp_path, "--fake", "--only", "1", "--mode", "prompt-only")["records"]
    assert [turn["user"] for turn in record["turns"]][1:] == ["yes"]
    assert record["turns"][0]["preview_total"] == record["order_total"] > 0 and record["passed"]


def test_a_run_in_which_the_model_never_answered_does_not_count(monkeypatch, tmp_path):
    """Genie finishes such a run without the model, and it once looked like 39 of 40."""
    class Offline(run_evals.FakeModel):
        def generate(self, *_):
            raise ModelUnavailable("no internet")

    monkeypatch.setattr(run_evals, "FakeModel", Offline)
    with pytest.raises(SystemExit, match="1 intents reported an error, so these numbers don't count"):
        evaluate(monkeypatch, tmp_path, "--fake", "--only", "1")
    assert "| Intents with an error | 1 |" in next(tmp_path.glob("*.md")).read_text()


def test_the_readme_repeats_the_saved_results():
    root = Path(__file__).parents[1]
    readme = (root / "README.md").read_text(encoding="utf-8")
    runs = {mode: [json.loads(path.read_text(encoding="utf-8"))
                   for path in sorted((root / "evals" / "results").glob(f"*-{mode}.json"))]
            for mode in ("genie", "prompt-only")}
    for label, key, digits in (
        ("Task success, of 40", "passed", 0), ("Broken rules", "violations", 0),
        ("Tool calls per intent", "tool_calls_per_intent", 1), ("Model calls per intent", "model_calls_per_intent", 1),
        ("First answer, usual", "first_reply_p50_seconds", 1),
        ("First answer, slowest 1 in 20", "first_reply_p95_seconds", 1), ("Cost per intent", "cost_usd_per_intent", 4),
    ):
        cells = re.search(rf"^\| {label} \| (.+) \| (.+) \|$", readme, re.M).groups()
        for cell, reports in zip(cells, runs.values(), strict=True):
            assert [float(number) for number in re.findall(r"[\d.]+", cell)] == [
                round(report["summary"][key], digits) for report in reports], label
    # The saved verdicts are still what the scorer says about the saved conversations.
    scorer = run_evals.load_scorer()
    for report in (report for reports in runs.values() for report in reports):
        assert report["summary"]["intents"] == 40 and not report["fake_model"]
        assert not report["summary"]["intents_with_errors"]
        for record in report["records"]:
            before = record["score"], record["violations"], record["passed"]
            run_evals.judge(record, scorer)
            assert (record["score"], record["violations"], record["passed"]) == before
