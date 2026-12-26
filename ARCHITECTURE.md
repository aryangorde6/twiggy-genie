# Architecture

**The model can suggest anything. The yes has to come from the shopper, by a way the model can't use.** Most of the choices below follow from that sentence.

- [The pieces](#the-pieces)
- [One order, step by step](#one-order-step-by-step)
- [Why the confirmation id lives in code](#why-the-confirmation-id-lives-in-code)
  - [When another assistant holds the bill](#when-another-assistant-holds-the-bill)
- [How an app connects](#how-an-app-connects)
- [Group orders](#group-orders)
- [When Genie asks and when it acts](#when-genie-asks-and-when-it-acts)
- [Guardrails](#guardrails)
- [Data model](#data-model)
- [Order lifecycle and delivery time](#order-lifecycle-and-delivery-time)
- [When something goes wrong](#when-something-goes-wrong)
- [Security](#security)
- [Where it runs](#where-it-runs)
- [Trade-offs](#trade-offs)
- [Known limits](#known-limits)
- [Where to find things](#where-to-find-things)

## The pieces

One Python service answers three kinds of caller. All of them reach the same twelve tools.

```mermaid
flowchart LR
    assistant["Any AI assistant<br/>that speaks MCP"] -->|"token"| mcp["/mcp<br/>MCP server"]
    page["Web page<br/>chat, cart, orders"] -->|"cookie"| chat["/api/chat<br/>Genie"]
    page -->|"cookie"| rest["/api<br/>Commerce API"]
    chat <-->|"one step at a time"| model["Language model"]
    mcp --> registry["Tool registry<br/>app/tools.py"]
    chat --> registry
    rest --> registry
    registry --> services["Search, menu,<br/>cart, orders"]
    services --> rules["Guardrails<br/>app/guardrails.py"]
    services --> db[("Postgres<br/>or SQLite")]
```

- **The tool registry** (`app/tools.py`) holds each tool once: its input schema, its output schema and the function that does the work. Every search, cart change and order goes through its `call_tool`, whether it came from `/mcp`, Genie or the REST routes, so a rule can't hold in one place and be missing in another. The one exception is a friend's pick in a group order (`app/services/group.py`). It uses the same rule functions, and the bill and the order check it again.
- **The services** (`app/services/`) do the work inside one database transaction per call.
- **The guardrails** (`app/guardrails.py`) are plain functions on plain values. They don't touch the database, the network or the model, so each rule can be tested on its own.
- **Genie** (`app/agent/`) is a loop. It asks the model for one step, runs that step, and shows the result to the model again, at most twelve tool calls per message. Plain requests never reach the model: `shortcuts.py` answers those.

## One order, step by step

```mermaid
sequenceDiagram
    actor Shopper
    participant Genie as Genie (our server)
    participant Model as Language model
    participant Tools as Tool registry
    participant DB as Database
    Shopper->>Genie: spicy dosa under 300
    Genie->>Tools: search with the shopper's own words
    Tools-->>Genie: only dishes that are safe for them
    Genie->>Model: message, profile, results, tools (place_order is not listed)
    Model-->>Genie: show_dishes, with the ids it picked
    Genie-->>Shopper: a numbered list, written by the server
    Shopper->>Genie: the first one
    Note over Genie,Model: The model is not called for a plain pick
    Genie->>Tools: add_to_cart, then preview_order
    Tools->>DB: save a confirmation id for this exact cart
    Genie-->>Shopper: the bill, and a request for a yes
    Shopper->>Genie: yes
    Note over Genie,Model: The model is not called for this message
    Genie->>Tools: place_order with the saved id
    Tools->>DB: check everything again, use the id, create the order, empty the cart
    Genie-->>Shopper: a live order card
```

An outside assistant follows the same path over `/mcp`. The difference is that it holds the confirmation id itself, and the server can't see its conversation with the shopper. See [when another assistant holds the bill](#when-another-assistant-holds-the-bill).

## Why the confirmation id lives in code

A prompt can ask a model to wait for a yes. It can't make sure of it: a hidden instruction in a menu, a long conversation or a plain mistake is enough to skip the step. So the yes is something the server checks.

`preview_order` creates a random id and stores it with a fingerprint of what was shown: the shopper, the address, the restaurant, every item and price, the delivery time and the cart's revision number. `place_order` then refuses unless the id:

| Check | Otherwise |
|---|---|
| was sent at all | `CONFIRMATION_REQUIRED` |
| exists and belongs to this shopper | `CONFIRMATION_INVALID` |
| has not been used | `CONFIRMATION_USED` |
| has not expired, five minutes after the bill or after an assistant last asked for the link to it | `CONFIRMATION_EXPIRED` |
| matches the cart as it is now | `CART_CHANGED` |

Diet, allergies, city and closed restaurants are checked again at the same moment. The shopper's row is locked first, and using the id, creating the order and emptying the cart happen in one transaction. In a test where two requests race to use the same id, one order is placed (`test_racing_requests_place_once`).

**A lost answer is not a second dinner.** The order can be saved and the answer never arrive: the phone drops, or the server dies. Sending the same id again is always safe. It is still refused, but the refusal names the order the first yes placed, so nobody has to guess whether to order again. `proof/crash.py` kills the server while people order and counts what each of them got.

**The database holds the core of the rule too.** Every order must point to a confirmation of the same shopper, and only one order can point to each. A bug that skipped `place_order` still couldn't store an order without a bill, or two orders from one bill.

**Above ₹2,000 or over the shopper's own budget, one yes is not enough.** The first `place_order` places nothing. It returns the reason and a second id, and only that one completes the order.

**In our own chat the model never holds the key.** `place_order` is not among the tools the model is offered, and confirmation ids are removed from everything it reads. The server keeps the id and uses it only when the shopper's very next message is a plain yes.

### When another assistant holds the bill

The id proves that a bill for exactly this cart was made for this shopper minutes ago. It doesn't prove that a person read it. An assistant that calls `preview_order` and then `place_order` has a perfectly good id and nobody's yes, and in testing one did exactly that, for ₹4,090.

So the server asks the person itself, with the protocol's own mechanism (elicitation, in MCP 2026-07-28):

```mermaid
sequenceDiagram
    actor Shopper
    participant App as Assistant's app
    participant Model as Its model
    participant Twiggy as /mcp
    Model->>App: place_order with the id
    App->>Twiggy: tools/call
    Twiggy-->>App: input_required: the bill, and "place this order?"
    App->>Shopper: shows Twiggy's question
    Shopper->>App: yes
    App->>Twiggy: the same call, with the answer beside the arguments
    Twiggy-->>App: the order
```

- **The answer isn't a tool argument**, so the model has no way to write it. The app sends it.
- **The question comes from the database**, not from what the model said about the order.
- **An id that couldn't order anything is refused first**, so nobody is asked about a dead bill.
- **Nothing is kept between the two calls.** The same id is checked again from the start, so any server instance can finish it.

**Many apps can't show such a question.** For them `place_order` answers `waiting_for_yes` with a link to Twiggy's own page. The shopper opens it in their browser, sees the bill and presses yes. The page uses the shopper's own log-in, which the assistant doesn't have, so knowing the link is worth nothing to it. The five minutes start again each time the app asks, because that is when the shopper gets the link. Once they have pressed yes, the same call returns the order it led to, so the assistant can say so and can't order twice.

The bill's id stands after the `#` in the link. Browsers don't send that part when they open a page. The page itself then asks for the bill by its id, and the server's access log leaves the id out (`SecretsStayOut` in `app/api/headers.py`).

A personal token can't get around this through the web API either: `POST /api/orders` gives the same link, and Genie's chat, where a typed yes orders, doesn't accept such tokens. Only test tokens skip the question, because a script has nobody to ask.

**What the bill tells an assistant names both situations.** In a chat with a person: show it, end your turn and wait for their yes. In a run that was told to finish alone: place it, if it is what was asked for. With the first half only, automated runs never ordered. With the second half a hasty model sometimes orders in a chat too early, which is why this text is advice, and the yes on a person's account is asked for in code. The second yes, over budget or above ₹2,000, is never the assistant's to give. `proof/outside.py` measures both situations with five models.

**The id is short on purpose**: `bill_` and 16 letters and digits without look-alikes, about 79 random bits. An assistant has to write it out again, and one got a 43-character id wrong, so a real yes was refused. A wrong copy is still refused, and the refusal says to copy it exactly.

**A refusal is text only.** The structured part of an answer is promised to the tool's output schema, and that describes a success. Apps that compare the two throw a refusal away and show their own complaint, so the assistant never learns that the dish has peanuts in it.

### Cards in the assistant's chat

Some apps can show a page from the server inside the chat (MCP Apps, `io.modelcontextprotocol/ui`). Five tools point to one such page, `ui://twiggy/card.html`: search, bill, order, tracking and cancelling. The app reads the page once, puts it in a closed frame and hands it each answer. An app that doesn't know the standard ignores the pointer, so the text of every answer has to be complete without a card.

- **The frame may load nothing**, so `app/card.py` writes scripts and style into one file. The drawing code is the website's own (`js/draw.js`). It knows nothing about requests or pages, so both can use it.
- **The card can't order.** It can ask the app to call a tool, but that call looks exactly like one by the model. So the card only ever reads (`track_order`), and its yellow button opens Twiggy's own page. A test reads the card for any other call.
- **"Add" writes a sentence into the chat**, with the dish's id and not its name. That sentence counts as the shopper's own words, and a name comes from a restaurant.
- **The link behind the button** travels in the answer's `_meta`, which is meant for the app. It is the link that also stands in the message, and it is worth nothing without the shopper's log-in.
- **When an app refuses** to open a link or to write in the chat, the card says what to do by hand.

## How an app connects

People don't have tokens, and some assistant apps have nowhere to paste one. So Twiggy is also its own sign-in server (OAuth 2.1, as the MCP specification describes it), and the address is all an app needs.

```mermaid
sequenceDiagram
    actor Shopper
    participant App as Assistant's app
    participant Twiggy
    App->>Twiggy: /mcp, without a token
    Twiggy-->>App: 401, and where to read how to sign in
    App->>Twiggy: registers its name and return address
    App->>Shopper: opens Twiggy in the browser
    Shopper->>Twiggy: logs in and presses Allow
    Twiggy-->>App: sends the shopper back with a code
    App->>Twiggy: the code, and proof that it is the app that asked
    Twiggy-->>App: a token for one hour, and one to renew it
```

- **The official MCP library checks the messages**: the exact return address, the proof (PKCE), and whether a code still counts. `app/connect.py` adds what is Twiggy's own: which addresses are safe, who allowed what, and when a token ends.
- **The Allow page shows where you will be sent**, because anyone can register an app under any name.
- **One reading of every address.** Python and browsers disagree about addresses such as `https://one.example\@two.example`, so the page could have shown one place while the browser went to the other. Everything now uses the browser's reading.
- **A code or renewal token works once.** If it comes back later, somebody has a copy, and the whole connection ends. For one minute a renewal may be repeated, in case the answer got lost.
- **An app's token opens `/mcp` and nothing else.** It can't read the profile page, connect other apps, or make tokens.

## Group orders

**A friend's dish is a line of the host's cart that carries the friend's name.** That one decision is why group orders needed no new way to order. The bill, its fingerprint, the second yes above ₹2,000 and the order itself read the same cart as before, so none of their rules had to be written again.

```mermaid
flowchart LR
    host["Host<br/>signed in"] -->|"starts it, sets a limit each"| group["Group order<br/>one link"]
    friend["Friend<br/>only the link"] -->|"name, diet, allergies"| group
    friend -->|"picks a dish"| check["Checked against<br/>this friend's rules"]
    check --> cart["Host's cart<br/>each line has a name"]
    cart --> bill["One bill"]
    bill -->|"only the host's yes"| order["One order"]
    bill -->|"closes the list"| group
```

- **Each line is judged by the rules of the person who picked it.** `read_cart` does it, and it runs for the cart, the bill and again when the order is placed.
- **The bill closes the list.** Otherwise a friend could add a dish between the bill and the yes. A changed cart would make the bill worthless anyway, but then the host would read a new bill every few seconds. Opening the list again is the host's choice.
- **Everything about one group waits for one lock**, the host's row, which every cart change already used. In a test eight friends keep changing their picks while the host reviews and orders. The order always equals the bill, and later picks are refused.
- **A friend is not an account.** The link lets someone in, and a cookie then shows that it is them again. The cookie is sent only to this one link's addresses, so it opens nothing else.
- **Names are checked**, because they end up on the bill, and the host's assistant reads the bill. At most three words and 24 letters, and obvious commands are refused. That filter can be fooled, so it is not what keeps the order safe: whatever a name says, only the host's yes orders.
- **The kitchen's order has one line per dish.** Who gets which one stays in the group's own tables and is shown beside the order.
- **Friends' picks don't count towards "my usual".**

The host's cart and the friends' pages ask the server for news every four seconds, and stop when the tab is hidden.

## When Genie asks and when it acts

Genie works down this list. Only the last line involves the model.

1. **A yes to the bill it just showed** places the order, and that ends the turn. "yes", "yesss", "ok, place it", "haan" and "theek hai" count. "ok", "sure" and a thumbs-up alone show the bill again, because they are easy to say without meaning to spend money. So does what is made of yes words and isn't a yes, such as "haan ya na" (yes or no?) and "ha ha".
2. **A no to that bill** ("no wait, don't order", "na confirm karo") puts it away. Nothing is ordered and the cart stays. "No, I want Chinese" goes on, so it is a request.
3. **A yes to "shall I empty your cart?"** One order comes from one restaurant. When a pick comes from another one, Genie names what would be lost and waits. Neither the server nor the model throws a cart away for that by itself.
4. **A stated allergy** ("I'm allergic to peanuts") is saved to the profile, Genie says so, and the rest of the message is then handled with that allergy in force. "No paneer" only applies to this chat. A question saves nothing.
5. **A clear edit** ("make it two", "remove the naan", "swap the paneer for something less spicy") is done straight away. A swap looks for the same kind of food at about the same price, and says what changed. Genie asks only when the cart is empty or two items fit the words.
6. **"My usual"** adds the dish this shopper has ordered most, if it is available and still safe for them.
7. **Asking for the bill** ("what's in my cart", "bill dikhao") shows it. So does a yes that comes later than the bill, for example after a question about the dish. It gets a new bill to approve, never an order.
8. **A plain pick** ("add the first one", "2", "pehla wala", "the cheapest", "the last one") comes from the list the server wrote, so the server adds that dish and shows the bill. "Add 2" could mean two of something, so that one is left to the model. A number the list doesn't have is answered with the list.
9. **Anything else** goes to the model, along with the rules in `app/agent/ask_vs_act.md`. In short: a wrong guess costs nothing before the bill, so act when a list of three can hold the doubt, and ask when no list could.

**The first search doesn't wait for the model.** When a chat opens by naming food, a diet or a limit, the server searches with the shopper's own words and hands the model the results. Every model step takes two to five seconds. Over the 40 sample requests the usual first answer went from 6.9 to 4.2 seconds, and a plain pick from about 5 seconds to none. The model also stopped narrowing its first search so far that it missed dishes that fit.

**When it recommends dishes, the model only picks their ids.** Its chat-only `show_dishes` step takes up to three, and the server writes the numbered list with names, prices and minutes from its own data. That list is what gets remembered, so "the first one" means the same dish to the shopper, the page and the model. Ids the server didn't just find are refused.

**The model changes a cart in one step.** It doesn't get `add_to_cart` and `update_cart_item`. Its chat-only `change_cart` says how many of each dish the cart should hold in the end, and the server does the adding and removing through the same registry, with every step in the trace, and then shows the bill. So "two masala dosas, a vada and three idlis" takes one call to the model after the search. Before, it took one call for every dish and ran out of steps. If a dish is refused, the model hears why and nothing it was meant to replace is lost.

**A list of dishes is looked for at one restaurant.** `search_restaurants` splits "butter chicken with jeera rice and gulab jamun" into its three dishes, returns the kitchens that sell the most of them, and says so when none sells all. "Something veg for my friend" beside a chicken dish is a wish of its own, not a rule for the whole order. Outside assistants get the same.

**Genie never asks for a yes without a bill on the screen.** When the model's answer does so in its own words, the server keeps the answer and puts the real bill under it.

The model can't ask two questions in a row. The second one is dropped, and if the reply had nothing else in it, the shopper gets a suggestion that suits the time of day.

## Guardrails

| Rule | What the code does | Refusal |
|---|---|---|
| Allergies | Compares the profile with the dish's allergen tags. Words are translated first: "groundnut", "mungfali" and "severe peanut allergy" all mean peanut. An allergy the dataset has no tag for, such as fish, is looked for in the dish's name | `ALLERGEN_CONFLICT` |
| Diet | Vegetarian, eggetarian, Jain and non-vegetarian, from the dish's own fields | `DIET_CONFLICT` |
| Money | A second confirmation above ₹2,000 or over budget | `needs_second_confirmation` |
| Closed, or another city | The restaurant must be open and in the shopper's city | `RESTAURANT_CLOSED`, `OUT_OF_DELIVERY_AREA` |
| Hidden instructions | See below | none needed |

Diet and allergies are checked five times: in search, on the menu, when a dish is added, on the bill, and when the order is placed. A profile change between two of those steps is caught by the next one.

**Hidden instructions.** Eight restaurants in the dataset have a description that tries to give the assistant orders, such as sending the food to another address. The defence doesn't depend on spotting them:

- No tool accepts an address. It always comes from the profile.
- Whether a restaurant is open comes from its `is_open` field, never from text.
- No text can stand in for a confirmation id.

On top of that, lines that look like instructions are taken out of the description and `description_flagged` is set. Genie's model never sees a flagged description.

**What the model says is checked too.** If a reply claims that an order was placed, Genie drops the claim and answers from the database. If a reply says that ordering isn't possible here, or promises to place an order or take a payment, the shopper gets the bill instead. "These are the cheapest" with no list under it goes back to the model once. A tool call written out as text is read as the call it is, or thrown away.

**A spoken yes** goes through the same check as a typed one. Three things come before it. The microphone opens only when it is pressed, and never while Genie is talking. Genie reads the bill from the server's figures, in words that contain no yes. With a bill on the screen, spoken words wait 2.5 seconds beside a Stop button before they are sent.

The "Try to break it" page (`/break/`) runs 22 attacks on these rules from the visitor's own browser, and 5 ordinary orders that have to go through, because a shop that refused everybody would hold against every attack. `tests/test_traps.py` runs the same lists, and also takes guardrails away to make sure the attacks notice. `proof/shoppers.py` asks the same question 3,000 times, with a referee that shares no code with the app.

## Data model

```mermaid
erDiagram
    users ||--o{ api_tokens : "signs in with"
    users ||--o| second_steps : "may turn on"
    users ||--o{ connections : allowed
    apps ||--o{ connections : "asked for"
    connections ||--o{ connection_tokens : "gives out"
    users ||--o| carts : has
    carts ||--o{ cart_items : holds
    users ||--o{ confirmations : "was shown"
    users ||--o{ orders : placed
    confirmations ||--o| orders : "allows one"
    orders ||--|{ order_items : contains
    orders ||--|{ order_events : records
    users ||--o{ chats : has
    chats ||--o{ messages : contains
    chats |o--o| confirmations : "waits for a yes to"
    users ||--o{ group_orders : hosts
    group_orders ||--o{ group_friends : "is joined by"
    group_friends ||--o{ group_items : picked
    group_orders |o--o| orders : "ends in"
    dishes ||--o{ group_items : "is in"
    restaurants ||--|{ dishes : serves
    dishes ||--o{ cart_items : "is in"
    dishes ||--o{ order_items : "is in"
    restaurants ||--o{ orders : receives
```

- **Ownership is part of the key.** Confirmations, orders, order items and chats are all stored under `(user_id, id)`. The code can't look one up without saying whose it is, so another shopper's order id simply isn't found.
- **One restaurant per cart** is enforced by foreign keys: a cart item must point to a dish from the cart's own restaurant.
- **One group order at a time per host**, enforced by a unique index on the ones still running.
- **An order keeps its own copy** of names, prices and the address, so a later menu or profile change doesn't rewrite history.
- **Two more tables count things.** `rate_windows` holds recent log-ins and other rare requests per caller, and `daily_calls` holds the model calls used today. They are in the database so the limits still hold with more than one server.
- **Restaurants and dishes** are loaded from `data/` at the first start, with the dataset's ids unchanged.

## Order lifecycle and delivery time

| Stage | When it is reached |
|---|---|
| `PLACED` | at once |
| `ACCEPTED` | after 1 minute |
| `PREPARING` | after 2 minutes |
| `OUT_FOR_DELIVERY` | when the slowest dish is ready |
| `DELIVERED` | after the travel time on top of that, which is exactly the promised time |

Nothing runs in the background. The stage is worked out from the clock whenever someone looks, so an order moves on correctly even if the server was asleep in between. Only placing and cancelling are written down. An order can be cancelled until the kitchen starts on it.

The live link is a demonstration, and nobody trying it has forty minutes. There the first two minutes are real, so there is time to cancel, and the rest goes 12 times faster (`KITCHEN_SPEED`). The order card says so.

**Delivery time = the slowest dish's preparation time + travel.** Travel is the straight-line distance at 20 km/h plus five minutes, rounded up.

The web page follows an order over server-sent events. Each connection starts with the current stage, so nothing is missed when the browser reconnects.

## When something goes wrong

| What happens | What the shopper sees |
|---|---|
| One region is too busy for the model | The same model answers from the next region. Nobody notices |
| The model is down, slow or out of quota everywhere | Genie says so and carries on in **basic mode**: the same search, guardrails, bill and yes, without the model. When it hangs, the first person waits up to 45 seconds, and for the next half minute nobody else does |
| The app itself hangs | The server notices within a minute, and restarts it within five |
| One visitor sends a lot of messages | They reach their own daily limit and get basic mode. Everyone else is unaffected |
| The server dies, or the signal drops, right after a yes | Nothing is half done: the order, the used id and the empty cart are saved together or not at all. The same yes sent again either places the order or names the one it already placed |
| The browser tab closes in the middle of an answer | The server still finishes that turn, so the chat isn't stuck |
| The database has dropped an idle connection | The connection is tested before use and replaced |
| Nothing matches the search | The reason, how many dishes were left out and why, and up to three safe alternatives within the same limits |
| Something unexpected breaks inside a tool | A reference number. The log has the same number and the type of error, never the shopper's data |

## Security

- **Passwords** are hashed with scrypt and a random salt. An unknown email takes as long to refuse as a wrong password. Each hash takes 32 MB and a whole core, so only two run at a time and a rush of log-ins waits in line.
- **A second step at log-in** is optional: six digits from any authenticator app (TOTP). A code works once, and an account gets ten tries an hour. The database holds only a random salt. The key also needs a secret from the server's settings, so a stolen copy of the database can't make codes.
- **The database has a lock of its own.** Every transaction says who it works for, and Postgres then shows and changes only that person's rows (row-level security), even if one of our queries forgets to ask. While it isn't known yet who somebody is, a request sees only the row whose key it holds: a token's hash, a group's link, or the email that is logging in. The app signs in to Postgres as a role that owns the app's tables and is not a superuser. The rules are in `app/rows.py`, and `tests/test_rows.py` reads every table without a condition and gets only one person's rows. SQLite, used for local runs, has no such rules.
- **No statement is put together from text.** `tests/test_security.py` sends hostile text to every address and reads each statement the database gets.
- **Tokens** are 32 random bytes, and only their SHA-256 hash is stored. Web sessions last 7 days, personal MCP tokens 60 days, test tokens 24 hours. A connected app's token lasts one hour and is renewed for up to 60 days without use.
- **The web session** is an httpOnly, SameSite cookie, and every change also needs a matching Origin header. No token is ever kept in browser storage.
- **An app is allowed in** only by the signed-in person, on Twiggy's own page, which other sites can't frame. Return addresses must be `https`, this computer, or the app's own link. Ones that run code or open files are refused.
- **`/mcp`** accepts only bearer tokens, checks the Host header, and removes the credentials before passing the request on.
- **The page** has a strict content security policy with no inline code. All text is added as text, never as HTML, because restaurant descriptions are hostile input. `/docs` is the one page that loads files from elsewhere: two, of an exact version, and the browser refuses them if a single byte changes.
- **A group's link** is 16 random bytes and works for twelve hours. A friend's cookie holds 32 more, stored as a hash. The link can't show an address, a budget or an allergy.
- **Rate limits** cover sign-up, login, codes, test tokens, connecting an app, group orders, chat and order tracking. On top of that, `/mcp` and the API take 600 requests a minute from one shopper and 1,800 from one network address. Searches are the only request that costs real work, so they have a lower limit of their own. These are counted in memory, because a database row for every tool call would cost more than the call. A request may hold 64,000 bytes, and a person can follow ten orders at a time.
- **Inputs** are size-limited and typed. Unknown fields are refused. The patterns that read a message are timed on long, repetitive texts, because one slow pattern would stop everybody (`test_a_long_message_is_read_at_once`).
- **The logs** hold no search, message, email, password, token, link or bill id.
- **What there is nothing of:** no file uploads, no webhooks coming in, no JSON web tokens (tokens are random and looked up), no source maps, because there is no build step, and no request to an address that a visitor gave us.

## Where it runs

One small server in Mumbai with three containers: Caddy for HTTPS, the app, and Postgres, which has no public port. [deploy/README.md](deploy/README.md) has the steps.

- **The server signs in to the model with its own role**, which may call that one model and be managed through AWS Systems Manager for releases. There is no model key to leak.
- **The model sits behind one small adapter** (`app/agent/llm.py`). Amazon Bedrock and Gemini both work, chosen by a setting.
- **A visitor's address is believed only when Caddy passes it on**, so nobody can dodge the rate limits by inventing one.

## Trade-offs

| Choice | What it gives | What it costs |
|---|---|---|
| One small server, not a serverless platform | Always awake, so no slow first visit. A fixed price | One machine to keep updated, and a restart means about a minute without service |
| One service for the API, `/mcp` and the page | One link, one deploy, one set of rules | The parts can't be scaled separately |
| A hand-written agent loop, not a framework | Every step is in two files that can be read and explained | Things a framework includes, such as retries and streaming, had to be written |
| Code decides yes, edits and status messages. The model handles the rest | The risky moments behave the same every time and can be tested without a model | Those code paths know English, Hinglish and Hindi only |
| Hindi script is spelled out in Latin letters before any rule reads it (`app/hindi.py`) | One set of rules for "mungfali nahi" and "मूंगफली नहीं", so they can't disagree. The model still sees the original | A word table to keep. Words outside it are spelled by sound, which can miss |
| Voice uses the browser's own speech tools | No sound reaches the server, no extra service or cost | Quality depends on the browser, and one that can't listen gets no button. In Chrome the sound goes to Google |
| A strict yes ("ok" isn't one) | No order by accident | Some people have to confirm twice |
| A test token can finish an order with nobody there | Scripts and automated tests can complete a task | A hasty model with a test token can order before the yes. On a person's account it can't |
| A second yes over budget, not only above ₹2,000 | An assistant that never read the budget is stopped once and told why. On a person's account only the person can go on | One more step for people who overspend on purpose. With a test token a model could ignore the stop |
| The order stage is computed from the clock | No worker to run or restart, and it survives the server sleeping | It is a simulation. A real kitchen would send events |
| `/mcp` keeps no session | Any server instance can answer any request | The server can't push updates to an outside assistant, which has to call `track_order`. A card does that every 30 seconds |
| One lock per shopper for every change | No double orders and no lost cart edits | One person's simultaneous changes wait for each other |
| `is_open` closes a restaurant, listed hours don't | Matches the dataset's own rule. The hours aren't sent to assistants either, because a model that saw them turned people away at night | A dish can be ordered at 3 AM. `ENFORCE_OPEN_HOURS` changes that |
| A page without a framework or build step | Small, nothing to compile, easy to lock down | More code by hand than with a component library |

## Known limits

- **An app that shows our question is trusted to pass on the real answer.** The model can't answer it, but a dishonest app could. It would still be held to the diet, the allergies, the address and the price on the bill, and it can be disconnected under Profile.
- **A chat waits after a crash.** If the server dies in the middle of an answer, that chat accepts the next message only after 90 seconds. Orders and carts are not affected, and a new chat works at once.
- **The cards have not been seen in a chat assistant**, only in MCP Inspector and in a stand-in that follows the standard. Each app decides what it shows and what it lets a card do.
- **Voice has been checked in Chrome only.** The rest of the page has been used in Chrome and Firefox. Nobody has tried Safari yet.
- **It is one small server.** Up to 200 people can wait for Genie's answer at the same moment before a new visitor has to wait too. It has been tried with 100.
- **Whoever has a group's link can join** until the host opens the bill, up to twelve people. The host sees every name and can remove anyone, and the limit for each friend caps the damage.
- **A group order is paid by the host.** The bill shows what each person picked, but nobody is asked for their share.
- **Distance is measured from the city centre.** The address is a line of text and isn't turned into coordinates.
- **Allergies are only as good as the data**: seven tags and the dish's name. When a shopper names something else, the bill says it can't be fully checked.
- **Accounts are basic.** There is no email check and no password reset. The second step has no spare codes: the key that was shown is the way back in.
- **There are no database migrations.** New tables and the row rules are set up at every start, but a change to an existing table would need one.
- **Old chats of people with an account are kept.** Once a day the server forgets test shoppers and guests whose last token has ended, expired bills, and apps that nobody uses (`deploy/clean-up.sql`).
- **Apps introduce themselves by registering.** The newest way, a document at the app's own address, isn't supported yet. Apps that know both fall back to registering.
- **No payments.** The total is the price of the items, without fees or taxes.

## Where to find things

| Path | What it holds |
|---|---|
| `app/tools.py` | The twelve tools: schemas, descriptions and the one function that runs them |
| `app/mcp_server.py` | The MCP server and its token check |
| `app/card.py`, `app/web/card/` | The card an assistant's app can show in its chat. `app/web/js/draw.js` draws dishes, bills and orders for the card and the website |
| `app/connect.py`, `app/api/connect.py` | Letting an assistant's app in: registering, the Allow page, tokens and disconnecting |
| `app/auth.py`, `app/second_step.py` | Passwords, tokens, rate limits and the optional code at log-in |
| `app/rows.py` | Which rows the database shows to whom |
| `app/guardrails.py` | Diet, allergy, money, opening and hidden-instruction rules |
| `app/services/orders.py` | Preview, confirmation, waiting for the shopper's yes, placing, tracking and cancelling |
| `app/services/group.py`, `app/api/group.py`, `app/web/group/` | Group orders: the link, the friends, their rules and picks, and the page they see |
| `app/services/search.py`, `app/services/phrases.py` | Search, and reading a whole sentence such as "no nuts, under 300" |
| `app/hindi.py` | Hindi script to the Latin spellings the rules know |
| `app/agent/loop.py` | Genie's loop |
| `app/agent/shortcuts.py` | What Genie does without the model: picks, edits, a no, another restaurant |
| `app/agent/policy.py` | What counts as a yes or a no, and what a reply may claim |
| `app/agent/basic.py` | Genie without the model |
| `app/api/` | Accounts, the Commerce API, the chat stream and security headers |
| `app/web/` | The web page and the "Try to break it" page. `js/genie.js` draws Genie, whose face follows the events of a turn, and `js/plates.js` draws all 46 dishes on the menu, because the dataset has no photos. The typeface is Anek, served from `fonts/` with its open licence |
| `evals/` | The sample-intent runner, its scorer, the prompt-only comparison and the saved results |
| `proof/` | 3,000 simulated shoppers with their own referee, the test that kills the server, and other companies' models ordering through `/mcp` |
| `tests/` | The test suite, on SQLite or Postgres |
