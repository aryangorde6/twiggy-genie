from unittest.mock import Mock

import httpx
import pytest
from google import genai
from google.genai import errors, types

from app.agent.llm import Gemini, ModelUnavailable
from app.config import Settings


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


@pytest.mark.parametrize("failure", [httpx.ReadTimeout("slow"), httpx.ConnectError("down")])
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
