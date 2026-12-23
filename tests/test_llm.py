import ast
import sys
from pathlib import Path
from unittest.mock import Mock

import httpx2
import pytest
from google.auth import exceptions as auth_exceptions
from google import genai
from google.genai import errors, types

from app.agent import llm
from app.agent.llm import Gemini, ModelUnavailable
from app.config import Settings
from tests.test_genie import data, run
from tests.test_transactions import sessions as sessions


@pytest.mark.parametrize("vertex", [False, True])
def test_provider_configuration_and_timeout(monkeypatch, vertex):
    client = Mock()
    monkeypatch.setattr(genai, "Client", client)
    config = Settings(
        google_genai_use_vertexai=vertex, gemini_api_key="unit-test-only",
        google_cloud_project="test-project", gemini_model="test-model",
    )
    model = Gemini(config)
    assert model.client is client.return_value
    args = client.call_args.kwargs
    assert args["vertexai"] is vertex and ("api_key" in args) is not vertex
    assert args["http_options"].timeout == 15000
    assert args["http_options"].retry_options.attempts == 1


@pytest.mark.parametrize("code, attempts", [(429, 2), (503, 2), (400, 1)])
def test_retry_only_transient_errors_once(monkeypatch, code, attempts):
    monkeypatch.setattr("app.agent.llm.time.sleep", lambda _: None)
    model = Gemini(Settings(gemini_model="test-model"))
    model.client = Mock()
    model.client.models.generate_content.side_effect = errors.APIError(code, {})
    charge = Mock()
    with pytest.raises(ModelUnavailable):
        model.generate("test", [{"role": "user", "text": "dosa"}], [], charge)
    assert model.client.models.generate_content.call_count == charge.call_count == attempts


def test_usage_and_function_signature_round_trip():
    model = Gemini(Settings(gemini_model="test-model"))
    model.client = Mock()
    call = model.client.models.generate_content
    call.return_value = types.GenerateContentResponse(
        candidates=[types.Candidate(content=types.Content(parts=[types.Part(
            function_call=types.FunctionCall(name="view_cart", args={}, id="call"),
            thought_signature=b"signature",
        )]))],
        usage_metadata=types.GenerateContentResponseUsageMetadata(
            prompt_token_count=21, candidates_token_count=4, thoughts_token_count=3,
        ),
    )
    history = [{"role": "user", "text": "cart"}]
    response = model.generate("test", history, [], Mock())
    assert response.tool == "view_cart" and response.input_tokens == 21 and response.output_tokens == 7
    history.append({"role": "tool", "name": response.tool, "arguments": {}, "result": {"total": 10},
                    "signature": response.signature, "call_id": response.call_id})
    model.generate("test", history, [], Mock())
    contents = call.call_args.kwargs["contents"]
    assert contents[-2].parts[0].thought_signature == b"signature"
    assert contents[-1].parts[0].function_response.id == "call"
    assert call.call_args.kwargs["config"].automatic_function_calling.disable


@pytest.mark.parametrize("failure", [
    httpx2.ReadTimeout("slow"), httpx2.ConnectError("down"), auth_exceptions.TransportError("no token"),
    OSError("reset"),
])
def test_timeouts_and_lost_connections_count_as_unavailable(monkeypatch, failure):
    monkeypatch.setattr("app.agent.llm.time.sleep", lambda _: None)
    model = Gemini(Settings(gemini_model="test-model"))
    model.client = Mock()
    model.client.models.generate_content.side_effect = failure
    with pytest.raises(ModelUnavailable):
        model.generate("test", [{"role": "user", "text": "dosa"}], [], Mock())
    assert model.client.models.generate_content.call_count == 2


def _response(*parts, finish="STOP"):
    return types.GenerateContentResponse(
        candidates=[types.Candidate(content=types.Content(parts=list(parts)), finish_reason=finish)],
        usage_metadata=types.GenerateContentResponseUsageMetadata(prompt_token_count=10),
    )


def test_an_unusable_reply_is_retried_once_and_both_are_counted():
    model = Gemini(Settings(gemini_model="test-model"))
    model.client = Mock()
    call = model.client.models.generate_content
    call.side_effect = [_response(finish="MALFORMED_FUNCTION_CALL"), _response(types.Part(text="Dosa."))]
    reserve = Mock()
    reply = model.generate("test", [{"role": "user", "text": "dosa"}], [], reserve)
    assert reply.text == "Dosa." and reply.input_tokens == 20 and reserve.call_count == 2
    call.side_effect = [_response(types.Part(text=" ")), types.GenerateContentResponse()]
    with pytest.raises(ModelUnavailable):
        model.generate("test", [{"role": "user", "text": "dosa"}], [], reserve)


def test_the_real_adapter_against_a_dead_server_leads_to_basic_mode(sessions, monkeypatch):
    monkeypatch.setattr("app.agent.llm.time.sleep", lambda _: None)
    monkeypatch.setenv("GOOGLE_GEMINI_BASE_URL", "http://127.0.0.1:9")
    settings = Settings(gemini_model="test-model", gemini_api_key="unit-test-only")
    model = Gemini(settings)
    try:
        _, events = run(sessions, model, "masala dosa", settings=settings)
    finally:
        model.close()
    assert data(events, "error")[0]["code"] == "MODEL_UNAVAILABLE"
    assert data(events, "done")[0]["model_calls"] == 2
    assert "Masala Dosa" in data(events, "text")[0]["text"]


def test_the_app_imports_only_what_production_installs():
    root = Path(__file__).parents[1]
    declared = {"anyio", "boto3", "botocore", "fastapi", "google", "mcp", "pydantic", "sqlalchemy", "starlette", "uvicorn", "app"}
    used = set()
    for path in (root / "app").rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Import):
                used |= {name.name.partition(".")[0] for name in node.names}
            elif isinstance(node, ast.ImportFrom) and not node.level:
                used.add(node.module.partition(".")[0])
    assert used - declared <= sys.stdlib_module_names


def test_a_step_the_app_took_reaches_both_providers():
    """The first search is not the model's own call, so there is no hidden reasoning to send back."""
    step = {"role": "tool", "name": "search_restaurants", "arguments": {"query": "dosa"}, "result": {"note": None},
            "signature": None, "call_id": llm.APP_STEP}
    messages = [{"role": "user", "text": "dosa"}, step]
    call, _ = llm._contents(messages)[-2:]
    assert call.parts[0].thought_signature == b"skip_thought_signature_validator"
    _, asked, answered = llm._turns(messages)
    assert [list(part) for part in asked["content"]] == [["toolUse"]]
    assert answered["content"][0]["toolResult"]["toolUseId"] == asked["content"][0]["toolUse"]["toolUseId"]
