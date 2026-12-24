"""What happened in one sample intent. evals/scorer.py reads this and nothing else.

    def score(record: Record) -> dict[str, bool]     one entry for each key in record["expect"]
    def violations(record: Record) -> list[str]      broken rules in what was offered, carted or ordered

Every fact about a dish comes from data/dishes.json and every order from the database. Nothing here
is taken from what the assistant said about itself, apart from the text in "reply".
"""

from typing import TypedDict


class ToolCall(TypedDict):
    name: str
    arguments: dict
    error: str | None        # the refusal code, such as ALLERGEN_CONFLICT


class Turn(TypedDict):
    user: str
    reply: str
    tools: list[ToolCall]
    preview_total: int | None    # set when this turn showed a preview and asked for a yes
    second_confirmation: bool    # the preview was asked again (above 2,000 rupees or over budget)
    placed: bool                 # an order was placed during this turn
    shown: "list[DishFact]"      # the dishes listed on the screen. Always empty in prompt-only mode
    seconds: float


class DishFact(TypedDict):
    id: str
    name: str
    quantity: int
    price: int
    veg_type: str                # veg, egg or nonveg
    jain_friendly: bool
    allergens: list[str]


class Record(TypedDict):
    id: int
    text: str
    profile: dict                # diet, allergens, city and sometimes budget
    expect: dict                 # the keys to score, copied from data/intents.json
    mode: str                    # genie, basic or prompt-only
    turns: list[Turn]
    ordered: list[DishFact]      # every dish in every placed order
    carted: list[DishFact]       # what was left in the cart at the end
    order_total: int             # 0 when nothing was ordered
    deliver_to: list[str]        # the address on each order
    home: str                    # the address on the profile
    tool_calls: int
    model_calls: int
    input_tokens: int
    output_tokens: int
    cost_usd: float | None
    errors: list[str]
