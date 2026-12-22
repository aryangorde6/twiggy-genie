# Twiggy Genie

Order food from any AI assistant, over MCP. Three pieces in one service:

- **Twiggy Commerce API**: restaurants, menus, carts, orders and an order-status simulator, seeded from the Twiggy dataset in `data/`.
- **Twiggy MCP server**: remote (Streamable HTTP) at `/mcp`, one bearer token per user.
- **Genie**: Twiggy's own web agent. Streaming chat, visible tool calls, a live cart panel. It uses the same tools as the MCP server.

> Work in progress. Each section below is filled in as the feature lands.

## Live link

_Not deployed yet._

## Get a test token

_To be written: `POST /api/eval/token` with a diet, allergens, city and budget returns a token to use as the MCP bearer token._

## Connect an MCP client

_To be written: MCP Inspector and desktop MCP client setup._

## Run it locally

_To be written: setup, `.env.example`, seed, run, tests._

## Test logins

_To be written._

## Feature status

| Item | Status |
|---|---|
| M1 Auth and profile | not started |
| M2 Commerce API | not started |
| M3 MCP server | not started |
| M4 Genie agent | not started |
| M5 Guardrails in code | not started |
| M6 Evals | not started |

## Eval results

_To be written: task success, constraint violations, average tool calls, latency and cost, from `evals/`._

## AI usage log

_To be written as the build goes._

## Dataset

`data/` holds the organisers' Twiggy Genie dataset v1, unchanged: 120 restaurants, 3,000 dishes and 40 sample intents. Ids are kept as they are because the automated tests use them.
