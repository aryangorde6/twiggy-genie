"""The Amazon Bedrock adapter, against botocore's own request checks and no network."""

from unittest.mock import Mock

import pytest
from botocore.exceptions import ClientError, NoCredentialsError, ReadTimeoutError
from botocore.stub import ANY, Stubber

from app.agent import prompts
from app.agent.llm import Bedrock, Gemini, ModelUnavailable, configured_model
from app.config import Settings
from tests.test_genie import data, run
from tests.test_transactions import sessions as sessions

SETTINGS = Settings(bedrock_model="test-model", bedrock_regions="ap-south-1")
USER = [{"role": "user", "text": "dosa"}]


@pytest.fixture
def model(monkeypatch):
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "unit-test-only")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "unit-test-only")
    monkeypatch.setattr("app.agent.llm.time.sleep", lambda _: None)
    adapter = Bedrock(SETTINGS)
    yield adapter
    adapter.close()


def answer(*content, stop="end_turn", cached=0):
    return {
        "output": {"message": {"role": "assistant", "content": list(content)}}, "stopReason": stop,
        "usage": {"inputTokens": 4, "outputTokens": 7, "totalTokens": 11 + cached,
                  "cacheReadInputTokens": cached, "cacheWriteInputTokens": 0},
        "metrics": {"latencyMs": 1},
    }


def test_the_setting_chooses_the_provider():
    assert isinstance(configured_model(SETTINGS), Bedrock)
    assert isinstance(configured_model(Settings(gemini_model="test-model")), Gemini)
    with pytest.raises(ModelUnavailable):
        configured_model(Settings()).generate("test", USER, [], Mock())


def test_timeout_and_no_hidden_retries(model):
    config = model.clients[0].meta.config
    assert (config.read_timeout, config.retries["total_max_attempts"]) == (15, 1)
    assert model.clients[0].meta.region_name == "ap-south-1"


def test_a_tool_call_and_its_reasoning_go_back_unchanged(model):
    with Stubber(model.clients[0]) as stub:
        stub.add_response("converse", answer(
            {"reasoningContent": {"redactedContent": b"hidden"}}, {"text": "Looking."},
            {"toolUse": {"toolUseId": "call_1", "name": "view_cart", "input": {}}},
            stop="tool_use", cached=30,
        ), {"modelId": "test-model", "system": [{"text": "rules"}], "inferenceConfig": ANY,
            "messages": [{"role": "user", "content": [{"text": "dosa"}]}], "toolConfig": ANY})
        reply = model.generate("rules", USER, prompts.declarations(), Mock())
        assert (reply.tool, reply.arguments, reply.call_id) == ("view_cart", {}, "call_1")
        # Cached input is still input. Leaving it out would make a run look almost free.
        assert (reply.input_tokens, reply.output_tokens) == (34, 7)

        done = {"role": "tool", "name": "view_cart", "arguments": {}, "result": {"total": 10},
                "signature": reply.signature, "call_id": reply.call_id}
        stub.add_response("converse", answer({"text": " ₹10 so far. "}), {
            "modelId": "test-model", "system": ANY, "inferenceConfig": ANY, "toolConfig": ANY,
            "messages": [
                {"role": "user", "content": [{"text": "dosa"}]},
                {"role": "assistant", "content": [
                    {"reasoningContent": {"redactedContent": b"hidden"}},
                    {"toolUse": {"toolUseId": "call_1", "name": "view_cart", "input": {}}}]},
                {"role": "user", "content": [
                    {"toolResult": {"toolUseId": "call_1", "content": [{"json": {"total": 10}}]}}]},
            ]})
        assert model.generate("rules", [*USER, done], prompts.declarations(), Mock()).text == "₹10 so far."


def test_messages_start_with_the_user_and_take_turns(model):
    history = [{"role": "assistant", "text": "cut off"}, {"role": "user", "text": "hi"},
               {"role": "user", "text": "note"}, {"role": "assistant", "text": "hello"}, *USER]
    with Stubber(model.clients[0]) as stub:
        # Without tools there is no toolConfig, because an empty list is refused.
        stub.add_response("converse", answer({"text": "Dosa."}), {
            "modelId": "test-model", "system": ANY, "inferenceConfig": ANY,
            "messages": [
                {"role": "user", "content": [{"text": "hi"}, {"text": "note"}]},
                {"role": "assistant", "content": [{"text": "hello"}]},
                {"role": "user", "content": [{"text": "dosa"}]},
            ]})
        assert model.generate("rules", history, [], Mock()).text == "Dosa."


@pytest.mark.parametrize(("status", "attempts"), [(429, 2), (503, 2), (408, 2), (424, 2), (400, 1), (403, 1)])
def test_retry_only_transient_errors_once(model, status, attempts):
    model.clients = [Mock()]
    model.clients[0].converse.side_effect = ClientError(
        {"Error": {"Code": "Refused"}, "ResponseMetadata": {"HTTPStatusCode": status}}, "Converse")
    charge = Mock()
    with pytest.raises(ModelUnavailable):
        model.generate("test", USER, [], charge)
    assert model.clients[0].converse.call_count == charge.call_count == attempts


@pytest.mark.parametrize("failure", [ReadTimeoutError(endpoint_url="x"), NoCredentialsError(), OSError("reset")])
def test_lost_connections_count_as_unavailable(model, failure):
    model.clients = [Mock()]
    model.clients[0].converse.side_effect = failure
    with pytest.raises(ModelUnavailable):
        model.generate("test", USER, [], Mock())


def test_after_a_model_that_hangs_the_next_people_do_not_wait_for_it(model, monkeypatch):
    """Each hanging region costs 15 seconds. Only the first person pays that, not everybody during an outage."""
    now = [1000.0]
    monkeypatch.setattr("app.agent.llm.time.monotonic", lambda: now[0])
    model.clients = [Mock()]
    ask, charge = model.clients[0].converse, Mock()
    ask.side_effect = ReadTimeoutError(endpoint_url="x")
    for _ in range(3):
        with pytest.raises(ModelUnavailable):
            model.generate("test", USER, [], charge)
    assert ask.call_count == charge.call_count == 2
    now[0] += 31
    ask.side_effect = [answer({"text": "Dosa."})]
    assert model.generate("test", USER, [], charge).text == "Dosa."


def test_a_model_that_answers_no_is_asked_again_at_once(model):
    model.clients = [Mock()]
    busy = ClientError({"Error": {"Code": "ThrottlingException"}, "ResponseMetadata": {"HTTPStatusCode": 429}}, "Converse")
    model.clients[0].converse.side_effect = [busy, busy, answer({"text": "Dosa."})]
    with pytest.raises(ModelUnavailable):
        model.generate("test", USER, [], Mock())
    assert model.generate("test", USER, [], Mock()).text == "Dosa."


def test_an_empty_reply_is_retried_once_and_both_are_counted(model):
    model.clients = [Mock()]
    model.clients[0].converse.side_effect = [
        answer({"reasoningContent": {"redactedContent": b"only thinking"}}, stop="max_tokens"),
        answer({"text": "Dosa."})]
    reserve = Mock()
    reply = model.generate("test", USER, [], reserve)
    assert (reply.text, reply.input_tokens, reserve.call_count) == ("Dosa.", 8, 2)


def test_a_dead_model_leads_to_basic_mode(sessions, model):
    model.clients = [Mock()]
    model.clients[0].converse.side_effect = NoCredentialsError()
    _, events = run(sessions, model, "masala dosa", settings=SETTINGS)
    assert data(events, "error")[0]["code"] == "MODEL_UNAVAILABLE"
    assert "Masala Dosa" in data(events, "text")[0]["text"]


def test_a_busy_region_hands_over_and_the_next_call_stays_there(monkeypatch):
    waited = Mock()
    monkeypatch.setattr("app.agent.llm.time.sleep", waited)
    model = Bedrock(Settings(bedrock_model="test-model", bedrock_regions="ap-south-1, us-east-1,us-west-2"))
    assert model.regions == ["ap-south-1", "us-east-1", "us-west-2"]
    busy = ClientError({"Error": {"Code": "ThrottlingException"}, "ResponseMetadata": {"HTTPStatusCode": 429}},
                       "Converse")
    model.clients = [Mock(converse=Mock(side_effect=busy)), Mock(converse=Mock(return_value=answer({"text": "Dosa."}))),
                     Mock(converse=Mock(side_effect=busy))]
    charge = Mock()
    for _ in range(2):
        assert model.generate("test", USER, [], charge).text == "Dosa."
    assert [client.converse.call_count for client in model.clients] == [1, 2, 0] and charge.call_count == 3
    assert not any(call.args[0] for call in waited.call_args_list)
    model.clients[1].converse.side_effect = busy
    with pytest.raises(ModelUnavailable):
        model.generate("test", USER, [], charge)
    assert [client.converse.call_count for client in model.clients] == [2, 3, 1]
