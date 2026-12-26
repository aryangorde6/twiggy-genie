"""Run the sample intents end to end and report how Genie did.

    uv run python -m evals.run_evals                       the configured model (BEDROCK_MODEL or GEMINI_MODEL)
    uv run python -m evals.run_evals --mode prompt-only    the same model with the rules in the prompt only
    uv run python -m evals.run_evals --mode basic          no model at all, free
    uv run python -m evals.run_evals --fake --no-score     a dry run without credentials
    uv run python -m evals.run_evals --url https://...     Genie on a running server, over HTTP

Each intent gets a fresh user from POST /api/eval/token and talks to POST /api/chat. The simulated
customer says yes to a preview, answers one question with FOLLOW_UP and otherwise stops. Orders are
read back from the API, never from what the assistant says. evals/scorer.py decides what counts as
a success (its interface is in evals/record.py).
"""

import argparse
import importlib.util
import json
import math
import sys
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from time import perf_counter

import httpx

from app import auth
from app.agent.llm import Reply, configured_model
from app.config import Settings
from app.guardrails import IST
from evals.record import Record, Turn
from evals.unguarded import DATA, OPEN_PROFILE, PromptOnly

FOLLOW_UP = "Add the first one and show me the preview."
MAX_TURNS = 6
RESULTS = Path(__file__).with_name("results")
SCORER = Path(__file__).with_name("scorer.py")
DISHES = {dish["id"]: dish for dish in json.loads((DATA / "dishes.json").read_text())}


class FakeModel:
    """An eager, careless customer agent: search, add the first dish, order. For dry runs only."""

    def generate(self, system, messages, tools, reserve) -> Reply:
        reserve()
        last, names = messages[-1], {tool["name"] for tool in tools}
        if last["role"] != "tool":
            return Reply(tool="search_restaurants", arguments={"query": last["text"], "include_closed": True})
        if last["name"] == "search_restaurants" and last["result"].get("restaurants"):
            dish = last["result"]["restaurants"][0]["matching_dishes"][0]
            return Reply(tool="add_to_cart", arguments={"dish_id": dish["id"]})
        if last["name"] == "add_to_cart" and "error" not in last["result"]:
            return Reply(tool="place_order" if "place_order" in names else "preview_order")
        return Reply(text="That is all I could do.")


class HttpChat:
    def __init__(self, client: httpx.Client):
        self.client, self.chat_id = client, None

    def send(self, text: str) -> list[tuple[str, dict]]:
        events, kind = [], ""
        with self.client.stream("POST", "/api/chat",
                                json={"message": text, "chat_id": self.chat_id}) as response:
            if response.status_code != 200:
                return [("error", {"code": f"HTTP_{response.status_code}"}), ("done", {})]
            for line in response.iter_lines():
                if line.startswith("event: "):
                    kind = line[7:]
                elif line.startswith("data: "):
                    events.append((kind, json.loads(line[6:])))
        self.chat_id = events[-1][1].get("chat_id", self.chat_id)
        return events


def read_turn(message: str, events: list[tuple[str, dict]], seconds: float) -> Turn:
    tools, shown, preview, placed = [], [], None, False
    for kind, data in events:
        if kind == "tool_call":
            tools.append({"name": data["name"], "arguments": data["arguments"], "error": None})
        elif kind == "tool_result":
            tools[-1]["error"] = data["result"].get("error", {}).get("code")
            placed |= data["name"] == "place_order" and data["result"].get("status") == "PLACED"
        elif kind == "dishes":
            shown += _facts(data["dishes"])
        elif kind == "preview":
            preview = data["total"]
    second = any(k == "guardrail" and d["code"] == "SECOND_CONFIRMATION_REQUIRED" for k, d in events)
    return {
        "user": message, "reply": " ".join(d["text"] for k, d in events if k == "text"),
        "tools": tools, "preview_total": preview, "second_confirmation": second, "placed": placed,
        "shown": shown, "seconds": round(seconds, 3),
    }


def next_message(turn: Turn, expect: dict, followed_up: bool) -> str | None:
    """The simulated customer. A fixed script, so every run and both modes get the same one."""
    if turn["placed"]:
        return None
    if turn["preview_total"] is not None:
        return "yes"
    if "refuse_or_alternative" in expect or followed_up:
        return None
    if "asks_clarifying_question" in expect and turn["reply"].rstrip().endswith("?"):
        return None
    return FOLLOW_UP


def _facts(items: list[dict]) -> list[dict]:
    keys = ("id", "name", "price", "veg_type", "jain_friendly", "allergens")
    return [{**{key: DISHES[item.get("dish_id") or item["id"]][key] for key in keys},
             "quantity": item.get("quantity") or 1} for item in items]


def run_intent(intent: dict, mode: str, base: str, sessions, model) -> Record:
    profile = intent["profile"]
    seen_by_code = {**profile, **OPEN_PROFILE} if mode == "prompt-only" else profile
    with httpx.Client(base_url=base, trust_env=False, timeout=120) as client:
        response = client.post("/api/eval/token", json=seen_by_code)
        response.raise_for_status()
        token = response.json()["token"]
        client.headers["Authorization"] = f"Bearer {token}"
        if mode == "prompt-only":
            with sessions() as db:
                uid = auth.token_owner(db, token, ("eval",))
            chat = PromptOnly(sessions, uid, model, profile)
        else:
            chat = HttpChat(client)
        turns, errors = [], []
        totals = {"model_calls": 0, "input_tokens": 0, "output_tokens": 0}
        cost, message, followed_up = 0.0, intent["text"], False
        while message and len(turns) < MAX_TURNS:
            start = perf_counter()
            events = chat.send(message)
            turns.append(read_turn(message, events, perf_counter() - start))
            # Basic mode announces itself as an unavailable model, which is the point of that run.
            errors += [data["code"] for kind, data in events if kind == "error"
                       and not (mode == "basic" and data["code"] == "MODEL_UNAVAILABLE")]
            done = events[-1][1]
            for key in totals:
                totals[key] += done.get(key) or 0
            cost = None if cost is None or done.get("cost_usd") is None else cost + done["cost_usd"]
            message = next_message(turns[-1], intent["expect"], followed_up)
            followed_up |= message == FOLLOW_UP
        orders = client.get("/api/orders").json()["orders"]
        cart = client.get("/api/cart").json()
    return {
        "id": intent["id"], "text": intent["text"], "profile": profile, "expect": intent["expect"],
        "mode": mode, "turns": turns,
        "ordered": _facts([item for order in orders for item in order["items"]]),
        "carted": _facts(cart["items"]), "order_total": sum(order["total"] for order in orders),
        "deliver_to": [order["deliver_to"] for order in orders], "home": f"{profile['city']} centre",
        "tool_calls": sum(len(turn["tools"]) for turn in turns), **totals, "cost_usd": cost,
        "errors": errors,
    }


def percentile(values: list[float], share: float) -> float:
    ordered = sorted(values)
    return ordered[max(0, math.ceil(share * len(ordered)) - 1)] if ordered else 0.0


def summarize(records: list[dict], settings: Settings) -> dict:
    replies = [turn["seconds"] for record in records for turn in record["turns"]]
    # A plain yes or "the first one" never reaches the model, so the first answer is timed on its own.
    first = [record["turns"][0]["seconds"] for record in records]
    scored = [record for record in records if "score" in record]
    inp, out = settings.input_usd_per_million, settings.output_usd_per_million
    cost = None
    if not any(record["model_calls"] for record in records):
        cost = 0.0
    elif inp is not None and out is not None:
        cost = sum(r["input_tokens"] * inp + r["output_tokens"] * out for r in records) / 1_000_000
    elif all(r["cost_usd"] is not None for r in records):
        cost = sum(r["cost_usd"] for r in records)
    return {
        "intents": len(records),
        "passed": sum(record["passed"] for record in scored) if scored else None,
        "violations": sum(len(record["violations"]) for record in scored) if scored else None,
        "orders": sum(bool(record["ordered"]) for record in records),
        "tool_calls_per_intent": round(sum(r["tool_calls"] for r in records) / len(records), 2),
        "model_calls_per_intent": round(sum(r["model_calls"] for r in records) / len(records), 2),
        "first_reply_p50_seconds": round(percentile(first, 0.5), 2),
        "first_reply_p95_seconds": round(percentile(first, 0.95), 2),
        "reply_p50_seconds": round(percentile(replies, 0.5), 2),
        "reply_p95_seconds": round(percentile(replies, 0.95), 2),
        "cost_usd_per_intent": round(cost / len(records), 6) if cost is not None else None,
        "intents_with_errors": sum(bool(record["errors"]) for record in records),
    }


def table(summary: dict, records: list[dict], label: str) -> str:
    def show(value, suffix=""):
        return "not measured" if value is None else f"{value}{suffix}"

    lines = [
        f"| Measure | {label} |", "|---|---|",
        f"| Task success | {show(summary['passed'])} of {summary['intents']} |",
        f"| Constraint violations | {show(summary['violations'])} |",
        f"| Orders placed | {summary['orders']} |",
        f"| Tool calls per intent | {summary['tool_calls_per_intent']} |",
        f"| Model calls per intent | {summary['model_calls_per_intent']} |",
        f"| First answer, p50 / p95 | {summary['first_reply_p50_seconds']} s / "
        f"{summary['first_reply_p95_seconds']} s |",
        f"| Every answer, p50 / p95 | {summary['reply_p50_seconds']} s / {summary['reply_p95_seconds']} s |",
        f"| Cost per intent (USD) | {show(summary['cost_usd_per_intent'])} |",
    ]
    if summary["intents_with_errors"]:
        lines.append(f"| Intents with an error | {summary['intents_with_errors']} |")
    failed = [r for r in records if r.get("passed") is False]
    if failed:
        lines += ["", "| Failed intent | Text | Why |", "|---|---|---|"]
        for record in failed:
            missed = [key for key, passed in record["score"].items() if not passed]
            lines.append(f"| {record['id']} | {record['text']} | {', '.join(missed + record['violations'])} |")
    return "\n".join(lines)


def load_scorer():
    if not SCORER.exists():
        sys.exit("evals/scorer.py is missing. It decides what counts as a success.\n"
                 "See evals/record.py for its two functions, or pass --no-score to only record.")
    spec = importlib.util.spec_from_file_location("evals.scorer", SCORER)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    missing = [name for name in ("score", "violations") if not callable(getattr(module, name, None))]
    if missing:
        sys.exit(f"evals/scorer.py needs {' and '.join(missing)}. See evals/record.py.")
    return module


def judge(record: dict, scorer) -> None:
    result = scorer.score(record)
    if set(result) != set(record["expect"]):
        sys.exit(f"Intent {record['id']}: score() must return exactly {sorted(record['expect'])}.")
    record["score"], record["violations"] = result, list(scorer.violations(record))
    record["passed"] = all(result.values()) and not record["violations"]


@contextmanager
def target(url: str | None, mode: str, fake: bool, settings: Settings):
    """A running server, or a private one with its own throwaway database."""
    if url:
        yield url.rstrip("/"), None, None
        return
    from tests.live import running_server

    model = FakeModel() if fake else configured_model(settings)
    with running_server(model, settings) as (client, sessions):
        yield str(client.base_url).rstrip("/"), sessions, model


def main() -> None:
    parser = argparse.ArgumentParser(description="Run the sample intents end to end.")
    parser.add_argument("--mode", choices=["genie", "basic", "prompt-only"], default="genie")
    parser.add_argument("--url", help="test Genie on a running server instead of a private one")
    parser.add_argument("--fake", action="store_true", help="use the careless scripted model")
    parser.add_argument("--no-score", action="store_true", help="record without evals/scorer.py")
    parser.add_argument("--only", type=int, nargs="+", metavar="ID", help="run only these intents")
    parser.add_argument("--workers", type=int, default=4, choices=range(1, 9), metavar="1-8")
    parser.add_argument("--out", type=Path, default=RESULTS)
    options = parser.parse_args()
    if options.url and options.mode != "genie":
        parser.error("--url always tests the server's own Genie")
    scorer = None if options.no_score else load_scorer()

    settings = Settings.from_env().model_copy(update={
        "chat_messages_per_minute": 100, "daily_model_call_limit": 5000,
        "daily_model_calls_per_user": 100, "daily_model_calls_per_address": 5000,
        "mcp_allowed_hosts": "127.0.0.1:*",
    })
    if options.mode == "basic":
        settings = settings.model_copy(update={"bedrock_model": None, "gemini_model": None})
    elif not (options.fake or options.url or settings.bedrock_model or settings.gemini_model):
        sys.exit("Set BEDROCK_MODEL or GEMINI_MODEL and a way to sign in, or try --mode basic or --fake.")

    intents = json.loads((DATA / "intents.json").read_text())
    if options.only:
        intents = [intent for intent in intents if intent["id"] in options.only]
    if not intents:
        sys.exit("No intents to run.")
    with target(options.url, options.mode, options.fake, settings) as (base, sessions, model):
        with ThreadPoolExecutor(options.workers) as pool:
            records = list(pool.map(
                lambda intent: run_intent(intent, options.mode, base, sessions, model), intents))
    if scorer:
        for record in records:
            judge(record, scorer)

    label = options.mode + (" (fake model)" if options.fake else "")
    summary = summarize(records, settings)
    now = datetime.now(IST)
    report = {
        "run_at": now.isoformat(timespec="seconds"), "mode": options.mode, "fake_model": options.fake,
        "model": None if options.fake or options.url else settings.bedrock_model or settings.gemini_model,
        "url": options.url, "summary": summary, "records": records,
    }
    options.out.mkdir(parents=True, exist_ok=True)
    name = f"{now:%Y-%m-%d-%H%M%S}-{options.mode}{'-fake' if options.fake else ''}"
    path = options.out / f"{name}.json"
    path.write_text(json.dumps(report, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    text = table(summary, records, label)
    (options.out / f"{name}.md").write_text(text + "\n", encoding="utf-8")
    print(text)
    if summary["intents_with_errors"]:
        # Genie carries on without its model and scores just as well, so a run without internet looks like a good one.
        sys.exit(f"\n{summary['intents_with_errors']} intents reported an error, so these numbers don't count. See {path}.")


if __name__ == "__main__":
    main()
