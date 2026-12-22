"""The documents name real things: tools, refusal codes, settings, tables and files."""

import re
from pathlib import Path

import pytest

from app.config import Settings
from app.db import Base
from app.services.common import MESSAGES
from app.tools import TOOLS

ROOT = Path(__file__).parents[1]
README, ARCHITECTURE = ((ROOT / name).read_text(encoding="utf-8") for name in ("README.md", "ARCHITECTURE.md"))
EXAMPLE = (ROOT / ".env.example").read_text(encoding="utf-8")


def test_readme_lists_every_tool_and_refusal_code():
    assert set(re.findall(r"^\| `([a-z_]+)` \|", README, re.M)) == set(TOOLS)
    assert not [code for code in MESSAGES if f"`{code}`" not in README]


def test_architecture_covers_every_table():
    assert not [table for table in Base.metadata.tables if not re.search(rf"\b{table}\b", ARCHITECTURE)]


def test_example_settings_are_the_real_ones_with_their_defaults():
    lines = dict(re.findall(r"^# ([A-Z_]+)=(.*)$", EXAMPLE, re.M))
    assert set(lines) == {name.upper() for name in Settings.model_fields} | {"PORT"}
    # A blank value replaces a default, and the Docker image does not start with a blank PORT.
    assert not re.findall(r"^[A-Z_]+=", EXAMPLE, re.M)
    defaults = {name: field.default for name, field in Settings.model_fields.items()}
    for name in ("google_cloud_location", "model_timeout_seconds", "daily_model_call_limit",
                 "daily_model_calls_per_user", "daily_model_calls_per_address",
                 "chat_messages_per_minute", "sim_speed", "enforce_open_hours"):
        assert getattr(Settings.model_validate({name: lines[name.upper()]}), name) == defaults[name]


@pytest.mark.parametrize("text", [README, ARCHITECTURE], ids=["README", "ARCHITECTURE"])
def test_paths_and_links_lead_somewhere(text):
    # Two files are written by hand and may be missing. The app and the runner say so when they are.
    paths = set(re.findall(r"`((?:app|evals|proof|tests|data)/[\w/.-]*)`", text)) - {
        "app/agent/ask_vs_act.md", "evals/results/"}
    paths |= {link for link in re.findall(r"\]\(([^)#]+)\)", text) if "://" not in link}
    assert paths and not [path for path in paths if not (ROOT / path).exists()]
    headings = {re.sub(r"[^\w -]", "", title.lower()).replace(" ", "-")
                for title in re.findall(r"^#+ (.+)$", text, re.M)}
    assert set(re.findall(r"\]\(#([^)]+)\)", text)) <= headings
