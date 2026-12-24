"""Check a running server from the outside, the way a visitor and an assistant would use it.

    python3 tests/smoke.py http://127.0.0.1:8080            the pages, /mcp and one whole order
    python3 tests/smoke.py https://... --model              also require that a real model answers the chat

It needs only Python. Each run creates one throwaway shopper and one order, then cancels it.
"""

import argparse
import json
import sys
import time
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

NAMED = {"search_restaurants", "get_menu", "add_to_cart", "view_cart", "preview_order", "place_order",
         "track_order", "cancel_order"}
PROFILE = {"diet": "veg", "allergens": ["peanut"], "city": "Bengaluru", "budget": 500}


def fetch(url: str, body: dict | None = None, token: str | None = None):
    """Return the status, the headers and the text, for refusals too."""
    headers = {"Accept": "application/json, text/event-stream", "User-Agent": "smoke-check"}
    if body is not None:
        headers["Content-Type"] = "application/json"
    if token:
        headers["Authorization"] = f"Bearer {token}"
    request = Request(url, json.dumps(body).encode() if body is not None else None, headers)
    try:
        with urlopen(request, timeout=60) as reply:
            return reply.status, reply.headers, reply.read().decode()
    except HTTPError as refusal:
        return refusal.code, refusal.headers, refusal.read().decode()


def wait_until_up(base: str, seconds: int = 60) -> None:
    end = time.monotonic() + seconds
    while True:
        try:
            if fetch(f"{base}/healthz")[0] == 200:
                return
        except (URLError, OSError):
            pass
        if time.monotonic() > end:
            sys.exit(f"{base} did not answer within {seconds} seconds.")
        time.sleep(0.5)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("url")
    parser.add_argument("--model", action="store_true", help="fail when Genie answers in basic mode")
    options = parser.parse_args()
    base, failed = options.url.rstrip("/"), []

    def check(name: str, ok, seen="") -> None:
        print(f"{'ok  ' if ok else 'FAIL'} {name}" + ("" if ok else f": {str(seen)[:300]}"))
        if not ok:
            failed.append(name)

    wait_until_up(base)
    for path in ("/", "/break/", "/docs", "/connect/", "/yes/", "/group/"):
        status, headers, _ = fetch(base + path)
        check(f"{path} opens with its security headers", status == 200 and "Content-Security-Policy" in headers, status)

    ask = {"jsonrpc": "2.0", "id": 1, "method": "tools/list", "params": {}}
    status, headers, _ = fetch(f"{base}/mcp", ask)
    check("/mcp refuses a visitor without a token", status == 401, status)
    where = f"{base}/.well-known/oauth-protected-resource/mcp"
    check("and says where an app can sign in", where in headers.get("WWW-Authenticate", ""), headers.get("WWW-Authenticate"))
    guarded, server = (json.loads(fetch(url)[2]) for url in (where, f"{base}/.well-known/oauth-authorization-server"))
    check("the sign-in address is this server's own", guarded["resource"] == f"{base}/mcp"
          and guarded["authorization_servers"] == [server["issuer"]] == [base], (guarded, server))
    status, _, text = fetch(f"{base}/api/groups/{'x' * 22}")
    check("a made-up group link leads nowhere", status == 404 and "NOT_FOUND" in text, (status, text))
    status, _, text = fetch(f"{base}/api/eval/token", PROFILE)
    if status != 200:
        sys.exit(f"No test token: {status} {text[:300]}")
    token = json.loads(text)["token"]

    def mcp(method: str, params: dict) -> dict:
        status, _, text = fetch(f"{base}/mcp", {**ask, "method": method, "params": params}, token)
        return json.loads(text).get("result", {}) if status == 200 else {"status": status, "text": text}

    def call(tool: str, **arguments) -> dict:
        answer = mcp("tools/call", {"name": tool, "arguments": arguments})
        return json.loads(answer["content"][0]["text"]) if "content" in answer else answer

    def refused(tool: str, code: str, **arguments) -> None:
        answer = call(tool, **arguments)
        check(f"{tool} answers {code}", answer.get("error", {}).get("code") == code, answer)

    tools = {tool["name"]: tool for tool in mcp("tools/list", {}).get("tools", [])}
    check("the eight named tools are there with both schemas",
          all({"inputSchema", "outputSchema"} <= tools.get(name, {}).keys() for name in NAMED), sorted(tools))

    refused("add_to_cart", "ALLERGEN_CONFLICT", dish_id="D0754")
    refused("place_order", "CONFIRMATION_REQUIRED")
    refused("place_order", "CONFIRMATION_INVALID", confirmation_id="made-up")
    found = call("search_restaurants", query="something spicy", max_dish_price=300).get("restaurants") or []
    check("the search finds a dish under ₹300", found)
    if found:
        call("add_to_cart", dish_id=found[0]["matching_dishes"][0]["id"])
        bill = call("preview_order")
        order = call("place_order", confirmation_id=bill.get("confirmation_id"))
        check("the bill's id places the order", order.get("status") == "PLACED", order)
        again = call("place_order", confirmation_id=bill.get("confirmation_id")).get("error", {})
        check("the same yes again orders nothing and names the first order",
              again.get("code") == "CONFIRMATION_USED" and again.get("order_id") == order.get("order_id"), again)
        tracked = call("track_order", order_id=order.get("order_id"))
        check("the order can be tracked", tracked.get("status") in ("PLACED", "ACCEPTED"), tracked)
        cancelled = call("cancel_order", order_id=order.get("order_id"))
        check("the order can be cancelled", cancelled.get("status") == "CANCELLED", cancelled)

    status, _, text = fetch(f"{base}/api/chat", {"message": "something spicy under 300"}, token)
    check("Genie answers in the chat", status == 200 and "event: done" in text, text)
    basic = "MODEL_UNAVAILABLE" in text
    print("     Genie is in basic mode" if basic else "     Genie is using a model")
    if options.model:
        check("a real model answers", not basic)
    sys.exit(f"{len(failed)} failed" if failed else 0)


if __name__ == "__main__":
    main()
