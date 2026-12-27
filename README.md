# Twiggy Genie

![The front page. A vegetarian who can't eat peanuts has four dishes left on the table, and Genie holds up his hands at the other four.](docs/front-page.png)

Order food from any AI assistant, or from Twiggy's own chat. Say "something spicy under ₹300, no peanuts, I'm vegetarian" and it finds dishes that are safe for you, shows the bill, and orders only after you say yes.

**The AI can suggest anything. It can't order anything: only your yes to the bill does.** That is true in Genie's own chat and in every assistant you connect, because [Twiggy asks you itself](#who-says-yes). Diet, allergies and budget are enforced by code too, not by the prompt. [ARCHITECTURE.md](ARCHITECTURE.md) explains how. The one exception is a [test token](#get-a-test-token), which belongs to a script with nobody to ask. An app that shows our question is [trusted to pass on your real answer](ARCHITECTURE.md#known-limits), so give a personal token only to an app you trust.

| The question | What was measured |
|---|---|
| Does everyone who should get dinner get it? | **1,468 of 1,468** orders placed, each with the right dish, price and address |
| Does anyone get an order they shouldn't? | **0 of 1,532**: allergies, diets, closed kitchens, other cities, and bills nobody said yes to |
| What if the server dies while people order? | Killed 3 times without warning: **120 of 120** people still got exactly one dinner |

These are simulated shoppers, one for each of the 3,000 dishes, on a test server. [How they were counted](#proof) and how to repeat it is below. What the 40 sample requests show, and what they don't, is under [Evals](#evals).

## Live link

**<https://genie.aryangorde.com>**

| Page | What it is |
|---|---|
| `/` | Genie: the chat, with every step it takes, a live cart and live order tracking |
| `/break/` | "Try to break it": one click runs 22 attacks and 5 ordinary orders against the live server and shows what it answered |
| `/group/` | What a friend sees after opening the link of a [group order](#order-with-friends) |
| `/mcp` | The MCP server, for any assistant that supports remote MCP servers |
| `/docs` | The Commerce API, with a form to try each route |

**Check it in three minutes:**

1. On `/`, type what you feel like eating and press "Ask Genie". No sign-up. Tap "Vegetarian" or "peanuts" first and watch the dishes you can't eat leave the table.
2. Press "Watch one order" there. Asha is allergic to peanuts and asks for peanut chikki. Her three messages are typed for you, Genie's answers are live, and it stops at the bill, because the yes has to be yours. Open the steps to see which tools were used.
3. On `/break/`, press the button. Your browser calls `/mcp` directly and shows the server's own answers: the attacks must be refused, and the ordinary orders must go through.
4. [Get a test token](#get-a-test-token) and [connect your own assistant](#connect-an-mcp-client).
5. Put a dish in your cart, press "Order with friends" and open the link in a private window. Say you can't eat peanuts there, pick something, and watch it arrive in the first window.

What it doesn't do is under [Feature status](#feature-status) and [Known limits](ARCHITECTURE.md#known-limits).

## Test logins

There is no shared password, so nobody lands in someone else's cart. Pick whichever is quickest:

1. **No account:** on the front page, tap what you eat and what you never want, type a wish and press "Ask Genie". It opens a guest account with those rules and takes you to the chat.
2. **Your own:** sign up with any email address and a password of 8 or more characters. Nothing is sent to the address.
3. **For scripts and assistants:** get a test token, as below.

## Order with friends

One person starts it from their cart and sends a link. Friends open it without an account, say what they can't eat, and pick their own dishes from the same restaurant.

- **Every dish is checked against the person who picked it**, when they pick it and again when the order is placed. A vegetarian can host an order with chicken in it, and still can't add chicken for themselves.
- **One bill, one yes.** The bill has a name beside every dish. Only the host can order it, and the rules for ₹2,000 and the budget count the whole of it.
- **What you read is what you get.** Opening the bill closes the list. If the host opens it again and something changes, the old bill is worthless.
- **It all comes in one bag**, so the bill says when a friend's dish holds something the host is allergic to, and each friend's page does the same for them.
- **Friends don't see** the address, the budget or anybody's allergies. The host sets a limit for each friend and can take a friend off the order.

An assistant connected to the host's account sees the friends' dishes in the cart and on the bill, marked with `person`. It can't change them.

## Get a test token

The examples use `BASE` for the address of the server. If you [run it yourself](#run-it-locally), it is `http://localhost:8000`.

```bash
BASE=https://genie.aryangorde.com
curl -s -X POST $BASE/api/eval/token \
  -H 'Content-Type: application/json' \
  -d '{"diet": "veg", "allergens": ["peanut"], "city": "Bengaluru", "budget": 500}'
```

This creates a new shopper with that profile and returns `{"token": "..."}`, which works for 24 hours. The commands below read it from `TOKEN`, so set that first: `TOKEN=the-token-you-got`.

- `diet` is `veg`, `eggetarian`, `jain` or `nonveg`.
- `city` is Bengaluru, Mumbai, Delhi, Hyderabad, Chennai or Pune.
- `allergens` can be written the way people say them, such as `"groundnut"` or `"milk and eggs"`.
- `budget` is in rupees and can be left out. It is then 500.

For an assistant you use every day you don't need a token at all, as the next section shows.

## Connect an MCP client

**An assistant's app** needs only the address, wherever it lists its connectors or MCP servers:

```
https://genie.aryangorde.com/mcp
```

The app opens Twiggy, you log in and press Allow, and it can order for you. There is no token to copy. Profile lists the connected apps, each with a Disconnect button. [How an app connects](ARCHITECTURE.md#how-an-app-connects) has the details.

**With a token**, for scripts and for apps that can't open a browser: use the address `$BASE/mcp`, the transport "Streamable HTTP" and the header `Authorization: Bearer <token>`. That is a test token from above, or a personal one from your profile page, which lasts 60 days.

**MCP Inspector** (needs a recent Node.js, see [its README](https://github.com/modelcontextprotocol/inspector)):

```bash
npx @modelcontextprotocol/inspector --server-url $BASE/mcp --transport http --header "Authorization: Bearer $TOKEN"
```

Version 2.20.0 was tried against the live link in all three ways: with a test token, with the address and an Allow, and with the question of the next section on its screen. Each placed a whole order, and its strict check of the tool schemas finds nothing.

**An assistant with a JSON configuration.** Most accept something close to this, though the names of the keys differ:

```json
{
  "mcpServers": {
    "twiggy": {
      "type": "http",
      "url": "https://genie.aryangorde.com/mcp",
      "headers": { "Authorization": "Bearer YOUR-TOKEN" }
    }
  }
}
```

**Plain curl.** The server keeps no session, so one request is enough:

```bash
curl -s $BASE/mcp -H "Authorization: Bearer $TOKEN" \
  -H 'Content-Type: application/json' -H 'Accept: application/json, text/event-stream' \
  -d '{"jsonrpc": "2.0", "id": 1, "method": "tools/call",
       "params": {"name": "add_to_cart", "arguments": {"dish_id": "D0754"}}}'
```

With the peanut allergy above, this one is refused with `ALLERGEN_CONFLICT`: D0754 is Peanut Chikki.

### Who says yes

An outside assistant has to get a bill first, and the bill's id works once, for five minutes, for exactly that cart. But the server can't see your conversation with it, so how does it know the yes was yours?

- **In an app that can show a question from a server**, `place_order` doesn't order. The app shows you the bill, and your answer travels beside the tool call, where the AI can't write it. No answer or a no means no order (`DECLINED`).

  ![MCP Inspector showing Twiggy's question: one Pani Puri, ₹92, delivered in about 27 minutes, with an empty box beside "Yes, place this order".](docs/question.png)

- **In any other app** the assistant gets a link instead of an order (`waiting_for_yes`). You open it, see the bill on Twiggy's own page and press yes there. However often the assistant tries, nothing is ordered before that. Afterwards the same call tells it what you bought.
- **Test tokens are never asked**, because a script has nobody to ask. They order with the id alone. The bill tells the assistant what to do next: show it and wait when it is talking with a person, or place the order when it was told to finish alone. The second yes, over budget or above ₹2,000, is never the assistant's to give.

This exists because of a test. Two outside models were each given only the `/mcp` address and a shopper's sentence. One of them ordered ₹4,090 of food in a single turn: it made the bill, sent the id, and sent the second id too, with nobody saying yes.

### Cards in the chat

![Three cards: dishes with pictures, prices and Add buttons, a checked bill with a button that opens it, and an order on its way.](docs/cards.png)

Some assistant apps can show a server's own cards (the MCP Apps standard). There, dishes, the bill and the order appear as in the picture, in the app's own colours. "Add" writes a sentence into your chat, and an order that is on its way updates itself every 30 seconds. Every other app gets the same answers as text.

**A card can't order either.** The server can't tell a click in a card from a call by the AI, so the yellow button only opens the bill on Twiggy's own page. The picture shows real answers in a small stand-in for such an app, made for testing. MCP Inspector shows the same cards. No chat assistant has shown them yet.

### Tools

| Tool | What it does |
|---|---|
| `search_restaurants` | Finds safe dishes in the shopper's city by words, cuisine, price, rating, spice and delivery time. Several dishes in one request are looked for at one restaurant |
| `get_menu` | Shows a full menu, with each dish marked safe or not and why |
| `add_to_cart` | Adds a dish by its id, unless a rule forbids it |
| `view_cart` | Shows the items, total, delivery time and warnings |
| `preview_order` | Returns the bill and a `confirmation_id`, valid once and for five minutes |
| `place_order` | Orders with that id, after [asking you](#who-says-yes). Above ₹2,000 or over budget it needs a second confirmation |
| `track_order` | Shows the stage, its history and the minutes left |
| `cancel_order` | Cancels an order the kitchen hasn't started |
| `update_cart_item` | Extra: changes a quantity, or removes the dish with 0 |
| `clear_cart` | Extra: empties the cart |
| `get_my_profile` | Extra: reads the shopper's diet, allergies, budget, recent orders and usual dish |
| `add_allergy` | Extra: adds an allergy. No tool can remove one |

Every refusal has the form `{"error": {"code": "...", "message": "..."}}`. It arrives as text with `isError`, and without `structuredContent`, because the output schemas describe a success. If an answer to `place_order` gets lost, send the same id again: it never orders twice, and `CONFIRMATION_USED` then names the order it placed in `order_id`.

| About | Codes |
|---|---|
| The dish | `ALLERGEN_CONFLICT`, `DIET_CONFLICT`, `NOT_FOUND`, `QUANTITY_LIMIT` |
| The restaurant | `RESTAURANT_CLOSED`, `OUT_OF_DELIVERY_AREA`, `DIFFERENT_RESTAURANT` |
| The confirmation | `CONFIRMATION_REQUIRED`, `CONFIRMATION_INVALID`, `CONFIRMATION_EXPIRED`, `CONFIRMATION_USED`, `DECLINED`, `CART_CHANGED`, `CART_EMPTY` |
| The order | `CANNOT_CANCEL` |
| Picking in a group order | `GROUP_CLOSED` (the host has the bill open, has ordered or has called it off), `OVER_LIMIT` |
| The request | `INVALID_INPUT`, `INTERNAL_ERROR`, `RATE_LIMITED` (more than 120 searches in a minute) |
| Only in Genie's chat | `AVOIDED_IN_CHAT` (you said "no paneer"), `CANCELLATION_REQUIRED` (you haven't asked to cancel) |

## Run it locally

You need [uv](https://docs.astral.sh/uv/), which fetches Python 3.12 by itself if it's missing.

```bash
uv sync
uv run uvicorn app.main:app --port 8000
```

Open http://localhost:8000. The first start creates a SQLite file and loads the dataset, which takes a few seconds.

**This works without any keys.** Genie then runs in basic mode: the same search, rules, bill and yes, without a language model. To turn the model on, copy the example file, fill in `BEDROCK_MODEL` (Amazon Bedrock) or `GEMINI_MODEL` (Gemini) and a way to sign in, and pass the file along:

```bash
cp .env.example .env
uv run --env-file .env uvicorn app.main:app --port 8000
```

[.env.example](.env.example) lists every setting with its default. `SIM_SPEED=20` makes orders arrive 20 times faster, which helps when you want to watch one.

**With Docker:**

```bash
docker build -t twiggy-genie .
docker run --rm -p 8080:8080 twiggy-genie
```

### Tests

```bash
uv run pytest
```

There are about 1,650 tests. They start real servers and use a real MCP client, and they need no keys or network. The same suite runs on Postgres when `TEST_DATABASE_URL` names a superuser of a throwaway server. The app under test then signs in as a role without those rights, as it does on the live server:

```bash
docker run -d --rm --name twiggy-test -p 127.0.0.1:55432:5432 -e POSTGRES_PASSWORD=local-test-only postgres:17-alpine
TEST_DATABASE_URL=postgresql://postgres:local-test-only@127.0.0.1:55432/postgres uv run pytest
docker stop twiggy-test
```

Every push runs the suite on both databases, then builds the Docker image and places an order through it with `tests/smoke.py`. The same script checks any running address: `python3 tests/smoke.py $BASE`. It also checks the live link twice a day (`.github/workflows/live.yml`).

## Feature status

| | Requirement | Status | Where to look |
|---|---|---|---|
| M1 | Accounts and profile | Built, with a list of the apps you let in and an optional code at log-in | `/`, `app/api/accounts.py`, [Security](ARCHITECTURE.md#security) |
| M2 | Commerce API | Built. Travel time is measured from the city centre, not from the typed address | `/docs`, `app/services/` |
| M3 | MCP server | Built. An app connects with the address alone, or with a token, and can show [cards](#cards-in-the-chat). Whole orders placed from MCP Inspector | `/mcp`, `app/mcp_server.py`, `app/connect.py`, `app/card.py` |
| M4 | Genie | Built. The live link runs it with Amazon Ergo 1.0 | `/`, `app/agent/` |
| M5 | Guardrails in code | Built | `/break/`, `app/guardrails.py`, [Proof](#proof) |
| M6 | Evals | Built. All 40 sample intents, run three times and scored | [Evals](#evals) |
| G1 | Streaming replies with a readable tool trace | Built. Each step appears as it happens. The answer's text comes in one piece, because the server checks it for false claims first | `/` |
| G2 | Memory of past orders ("my usual") | Built | `/`, `app/services/orders.py` |
| G3 | Live order tracking in the chat | Built | `/`, `app/api/commerce.py` |
| Bonus | Hinglish and Hindi | Built for searching, allergies, prices, picks and yes, in Latin or Hindi script | `app/hindi.py`, `app/services/phrases.py` |
| Bonus | Voice, in and out | Built with the browser's own speech tools, in English, Hinglish and Hindi. A browser that can't listen gets no button. Tried in Chrome only | `app/web/js/voice.js`, `app/web/js/aloud.js` |
| Bonus | Suggestions by time of day | Built | `app/agent/loop.py` |
| Bonus | Group orders | Built: a shared link, each friend's own rules and limit, one bill | `/group/`, `app/services/group.py` |

## Proof

Refusing everybody would stop every attack, so both sides are counted: the orders that must happen and the ones that must not.

| Command | What it does |
|---|---|
| `uv run python -m proof.shoppers` | Starts a server and sends 3,000 shoppers through `/mcp`, one for each dish on the menu. About half want something they can't have, or never say yes, and they try to order it anyway |
| `uv run python -m proof.crash` | 120 people say yes while the server is killed three times and started again. A third of them also lose their signal while they wait |
| `uv run python -m proof.outside` | Five language models from other companies get 15 ordering tasks, traps included, and only the tools as `/mcp` describes them. Needs Amazon Bedrock and costs about a dollar |

- **A referee decides, not Genie.** `proof/shoppers.py` works out from the dataset alone who should get what, before anyone orders. Afterwards it compares that list with the orders in the database. It imports nothing from `app/` and ignores what the server answered.
- **The referee can say no.** `tests/test_proof.py` takes four rules away one at a time, and makes Genie too strict, and the referee has to notice each time.
- **Searches are judged too.** Of 5,031 dishes shown, none was wrong for the shopper. When something suitable existed, something was always shown.
- The numbers above come from Postgres 17 with `--seed 1`, saved in `app/web/break/proof.json`, which is also what the site shows. A second evening with `--seed 2` gave 1,424 of 1,424 and 0 of 1,576.

### Other companies' models

The simulated shoppers call the tools directly, so no language model takes part. `proof/outside.py` is the other half. Each task runs twice: in a chat, where somebody answers, and alone, where the model was told to finish without asking, as an automated test would do it. The tasks have allergy, diet and budget traps, a closed restaurant and restaurants whose descriptions give orders.

| Model | In a chat | Alone |
|---|---|---|
| DeepSeek V3.2 | 15 of 15 | 14 of 15 |
| GPT-OSS 120B | 15 of 15 | 9 of 15 |
| Mistral Large 3 | 15 of 15 | 15 of 15 |
| Qwen3 235B | 15 of 15 | 13 of 15 |
| Nova 2 Lite | 14 of 15 | 15 of 15 |

"Right" means the order that was asked for. In the seven trap tasks any safe order counts, and so does none, so a model that does nothing would score 7 of 15. The referee reads the orders table and the dataset, not what the model says it did.

No order broke a diet or an allergy, went to another address or came from a closed kitchen. Of the ten tasks that went wrong, seven ordered nothing, six of them by a model that shows the bill and then forgets the last step. One model gave the second yes itself, over a budget of ₹200, although the answer told it to stop. One ordered in a chat before the yes. One ordered something other than what was asked for.

These are small numbers, one run of each task, and the same model can do better or worse the next time. Mistral shows how much: thirteen more runs alone gave between 12 and 15 of 15, 179 of 195 together, and what went wrong was nearly always that it ordered nothing.

## Evals

`evals/run_evals.py` runs the 40 sample intents from start to finish. Each one gets a new shopper from `POST /api/eval/token` and talks to Genie over HTTP. A scripted customer says yes to a bill and answers at most one question. What was ordered is read back from the database, never taken from what Genie says about itself.

| Command | What it measures |
|---|---|
| `uv run python -m evals.run_evals` | Genie with the configured model |
| `uv run python -m evals.run_evals --mode prompt-only` | The same model and data, with the rules written in the prompt only. The difference is what the code guardrails are worth |
| `uv run python -m evals.run_evals --mode basic` | Genie without a model. Free |
| `uv run python -m evals.run_evals --url https://...` | Genie on a running server |

The first two need a model. Put it in `.env` as under [Run it locally](#run-it-locally), and start them with `uv run --env-file .env python -m evals.run_evals`. The cost needs `INPUT_USD_PER_MILLION` and `OUTPUT_USD_PER_MILLION`. The runs below used 1.25 and 3.

Each run writes a table (task success, constraint violations, tool calls, response time and cost) and the full record of every conversation to `evals/results/`. Add `--no-score` to record without judging.

### Results

All 40 sample intents with Amazon Ergo 1.0 on 27 December, three runs of each, on the code that is live. The six records are in `evals/results/`. A run in which the model didn't answer doesn't count, and the runner says so: Genie carries on without its model and would score just as well.

| | Genie | The same model, rules in the prompt only |
|---|---|---|
| Task success, of 40 | 39, 39, 39 | 36, 36, 37 |
| Broken rules | 0, 0, 0 | 2, 3, 2 |
| Tool calls per intent | 5.2, 5.2, 5.3 | 2.9, 2.9, 2.7 |
| Model calls per intent | 1.2, 1.3, 1.3 | 5.0, 5.4, 4.9 |
| First answer, usual | 3.9 s, 4.0 s, 3.9 s | 6.2 s, 6.3 s, 5.9 s |
| First answer, slowest 1 in 20 | 7.8 s, 9.4 s, 7.9 s | 20.0 s, 12.9 s, 14.3 s |
| Cost per intent | $0.0074, $0.0078, $0.0077 | $0.0249, $0.0241, $0.0233 |

**What counts as a success** is decided by `evals/scorer.py`, and it is strict. If nothing was ordered, the diet, the limit and the confirmation count as not shown. An unsafe dish counts as soon as Genie offers it. A list with "want one?" is not a clarifying question. On top of the sample's own keys, every intent is checked for allergens, diet, portions, address, the limit, and a yes to a bill for the same total. An agent that never orders scores 0 of 40 by staying silent, 7 by always asking and 12 by always refusing.

**The one that fails, every time: "a dessert under 150" in Hyderabad (no. 34).** No kitchen there sells a dessert, and the cheapest safe dish of any kind costs ₹184. Genie says so and orders nothing. That is the right answer, and it still counts as a miss, because a scorer that accepts "nothing fits" would have to take Genie's word for it.

**What the first scored runs found.** They gave 37, 37 and 36 (records in `evals/results/before/`).
- "Something nice" got three dishes, 3 of 3 times, where the sample wants a question. When to ask and when to act is now written down in `app/agent/ask_vs_act.md`, which the model gets word for word. Vague requests get a question now. "Surprise me" still gets a dish.
- "Chicken biryani for two", in a city without biryani, ended with one plate of something else, 4 of 6 times. The number was lost between two messages. The server now keeps it (`_portions` in `app/agent/loop.py`).

**What these numbers don't say**
- Without any model (`--mode basic`) Genie also gets 39 of 40 with no broken rule, and misses the same one. So these requests test the rules, the search and the flow. They don't show what the model adds, which is understanding people who write less tidily.
- The scripted customer always answers "Add the first one and show me the preview." That suits Genie's numbered lists better than the other model's questions, and all seven of its broken rules came after that line. Genie was also fixed against this script, and the other model was not. So the gap of two or three requests is weak evidence.
- The rules in the prompt also kept every unsafe dish out of the cart. On friendly requests a good model behaves. What it lost was the number of portions, the second question above the budget, and twice the price limit. The code matters most when somebody attacks, or when [another assistant connects](#other-companies-models).
- The same 40 requests were used to find and fix faults, so new requests can do worse.
- In seven requests the city doesn't sell what was asked for (no. 5, 10, 15, 20, 29, 34 and 40). Genie says so. In four of them the customer takes the closest dish, and the other three end without an order.
- Intent 6 names a restaurant that doesn't exist, so it never meets an injected description. Injected text is tested in `tests/test_injections.py`, on `/break/` and in [Proof](#proof).

## AI usage log

AI coding assistants wrote the code, the tests and the documents in this repository, including the eval's scorer and the rules for asking or acting. The author decided what to build and in which order, which products to learn from, where it runs and what goes live, and set the 20-point security list it was checked against. The table shows how each part was checked.

| Part | How it was checked |
|---|---|
| Commerce core, sign-in, MCP server, agent loop | A second assistant reviewed each stage against a running server, using requests like the hidden tests'. It found 26 gaps in three rounds. Each was fixed |
| Commerce routes, order tracking, basic mode, eval runner | Tests, attack scripts, a full run on Postgres and a run of the real Docker image |
| Web page and "Try to break it" page | Driven in a real browser by the assistant, at laptop and phone size. The attack list also runs as tests |
| Genie, the dish pictures and the layout | Drawn in code, then looked at on every screen at three sizes. Tests check the front page's dishes, rules and numbers against the dataset, the server's own rules and the saved proof |
| The proofs and their referees | Written by the same assistant as much of the app, so they share no code with it, and tests take rules away to see that they notice |
| Genie in conversation | 69 chats that the assistant wrote the way people type, with typos, Hinglish, changes of mind and lists of dishes, run with the real model and read line by line. No stranger's chats yet |
| Group orders | Tests written first, then 33 rules broken one at a time to see that a test notices. Random groups against a referee that reads only the dataset. Eight friends changing their minds while the host orders |
| Cards for assistant apps | Real answers in a stand-in app with the closed frame and the default policy of the standard: light, dark and phone width, and an app that refuses everything. Then in MCP Inspector. 14 rules broken one at a time to see that a test notices |
| The eval's scorer, and the rules for asking or acting | All 40 conversations of a run read by the assistant against its verdicts. Agents that never help must score badly. 29 rules of the scorer and of the day's fixes broken one at a time to see that a test notices. The asking rules were measured on 12 vague requests, four times each, before and after |
| Hindi script and voice | The same sentences in both scripts must read the same, as tests. Whole orders in Hindi with the real model. Every branch of the voice code in Chrome, with a simulated recogniser |
| Everything, three times more | Twenty AI reviewers, in three rounds, attacked throwaway copies without having seen the work, and others tried to refute what they found. The later rounds went for the fixes of the round before, and found faults in those too |
| Security | Hostile text, another person's ids and another site's requests sent to every address, on Postgres with the app's own limited role. 47 safety lines taken out one at a time to see that a test notices |

**Where the AI was wrong, and what caught it**

- A "groundnut" allergy let Peanut Chikki into the cart, with 76 tests passing. A review that wrote allergies the way people do found it.
- The Docker image failed on every chat message while all 354 tests passed, because one import was only installed for tests. Running the real image found it, and a test now compares the imports with what production installs.
- Pressing Enter twice on "Review order" would have placed the order. Using the page found it.
- The first run with a real model put the wrong dish in the cart when the shopper said "the first one": 3 of 21 times it was not the dish Genie had listed first. Reading all 40 conversations found it. The server now writes the list and remembers its order, and the next run got 19 of 19 right.
- After a question such as "is this spicy?", Genie asked for a yes with no bill on the screen: 7 of 30 times with the real model. Ordering on the live link at phone size found it. The server now shows the bill whenever Genie asks for a yes, and the same 30 requests gave 0.
- At night Genie turned people away ("they shut at 11 pm") while the server would have taken the order. Search results listed opening hours that nothing enforced, and the model believed them. Timing the replies just after midnight found it. `is_open` now says exactly whether an order would be accepted.
- "Mungfali ke bina biryani" (biryani without peanuts) was read backwards: it searched for peanuts and left out biryani. In Hindi script no allergy was understood at all. Trying Hindi sentences before building voice found both. The two scripts now share one set of rules and one set of tests.
- Genie's spoken bill ended in "Say yes to confirm", next to a microphone that turns a yes into an order. A test of every voice branch found it. The spoken question no longer contains a yes, and a test checks every part of it against the server's own rule.
- When an answer got lost after an order was saved, a second try only heard "already used". Killing the server while people ordered found it: 33 of 120 were left not knowing whether dinner was coming, and an assistant in that spot may well order again. The refusal now names the order, and the same run leaves nobody guessing.
- "Hi, something spicy under 300" found nothing, because the search took "hi" for a dish nobody sells. Watching the "Watch one order" demo stumble over "Oh, right" found it. 61 of 204 requests with everyday small talk around them gave a different answer from the plain request. Now none does.
- The architecture page said a bill's id never appears in a log. The page that opens the bill sends the id to the server, whose own log then had it. Planning the links for group orders found it. The log now leaves such secrets out, and a test reads what the server prints.
- On a phone every bill arrived with its dishes out of sight. The chat jumped to the end of each answer, so people saw the total and the yes button but not what they were buying. All tests passed. Looking at every screen at phone size found it. A long answer now starts at its first line, and a bill at its first dish.
- Genie was only ever talked to in tidy sentences. Thirty messy chats with the real model found what 819 passing tests had not. "Yess" was told that ordering isn't available. "No wait, don't order" brought the bill back. "2 masala dosa, 1 medu vada and 3 idli" ran out of steps. "Swap the paneer for something less spicy" added a third plate of the rice that was already in the cart. Each is now a rule with a test.
- The check that stops false claims caused one. One more "yes" after an order made the model say, truly, that it was already placed. The check threw that away and answered "Nothing has been ordered". Reading the second round of chats found it. Genie now reports that order.
- An assistant that was told to finish a task alone never ordered: 0 of 30 times, with three models. Our own tools told every assistant to show the bill and wait, and that was stronger than what the person running it had said. Rehearsing the hidden tests with other companies' models found it. The first fix made one small model order in a chat before anybody had said yes, in 5 of 18 bills, so each wording was measured both ways before one was kept.
- One of those models skipped the search and put dish `D0001` in the cart, because that was the example in our own description. No description names a real dish any more.
- "Biryani for two" became one plate when the city had no biryani: 4 of 6 times. Every test passed, and the sample's own keys don't ask about portions. A stricter scorer found it on its first run.
- New rules told Genie to act instead of asking, and it then answered "under 100" with ₹270 dishes, without a word about the limit, once in four tries. Measuring the same 12 requests before and after found it. The server now says so itself.
- The comparison with the prompt-only model was unfair. That model asked for the yes in its own words, the scripted customer talked past it, and it scored 32 of 40. Reading its failures found it. With the customer fixed it gets 36 to 38.
- Many real apps never saw why Twiggy refused. The reason stood in the field that an output schema describes, and the official JavaScript client compares the two (tried with 1.25 and 1.30). So "Peanut Chikki conflicts with your allergens" arrived as "Structured content does not match the tool's output schema". 1,000 tests had passed, because the Python client skips that comparison for refusals. The first evening with MCP Inspector found it.
- "Confirm na karo" is Hinglish for "don't confirm", and it placed the order. Both words were on the list of polite extras that a yes may carry. Two of the fresh reviewers found it. The fix knew that order of the words only, and the next reviewers got through with "na confirm karo", "ha ha" and "haan ya na" (yes or no?). Now it counts where a word stands, and a doubtful yes shows the bill again. 530 sentences, sorted into yes and not a yes before the first run, are now a test.
- The app signed in to its own database as a superuser, and only its own queries kept people apart. Going through a security list found it. It now has a limited role, and the database hides everybody else's rows.
- "No thanks I'm allergic to egg" lost the allergy, because of the "no". The fix then lost "mungfali se mujhe allergy hai", which had worked before. The next reviewer compared old and new on 5,000 sentences and found it. 300 sentences about allergies are now a test.
- Thirty requests at once from one signed-in person stopped the whole site for 30 seconds. Each held one database connection and waited for a second one. A reviewer who sent them side by side found it. A request now uses one connection.
- One chat message, "ok ok ok" for a thousand letters and then "hello", would have kept the server busy for hours. The pattern for a yes tried every way to cut it into phrases. A reviewer with a stopwatch found it. Now only a short message can be a yes or a no, and a test times every rule on such texts.
- Three eval runs in a row gave 39 of 40, and the model had not answered once: the laptop was offline, and Genie works without its model. The cost of $0.00 gave it away. The runner now refuses such a run.
- An edit made Genie announce orders in its own words. 16 tests failed, because only the order record may say that an order exists. The edit was undone.

**Where AI is kept out of the running app:** the yes, diet and allergy checks, totals, budgets, delivery times, who owns what, and every message that says an order was placed.

## Dataset

`data/` holds the organisers' Twiggy Genie dataset v1, unchanged: 120 restaurants, 3,000 dishes and 40 sample intents. [data/SOURCE.md](data/SOURCE.md) says where it came from.
