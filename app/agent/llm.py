"""One model decision at a time. Only the caller may execute tools."""

import logging
import time
from collections import deque
from collections.abc import Callable, Iterable
from copy import deepcopy
from dataclasses import dataclass, field
from functools import cached_property
from typing import Protocol

from app.config import Settings


@dataclass(frozen=True)
class Reply:
    text: str = ""
    tool: str | None = None
    arguments: dict = field(default_factory=dict)
    input_tokens: int = 0
    output_tokens: int = 0
    signature: bytes | None = None
    call_id: str | None = None


# How the call id starts for a tool step that the model did not ask for as a call.
APP_STEP = "app-step"


class Model(Protocol):
    def generate(self, system: str, messages: list[dict], tools: list[dict],
                 reserve: Callable[[], None]) -> Reply: ...


class ScriptedModel:
    def __init__(self, script: Iterable[Reply]):
        self.script = deque(script)
        self.requests = []

    def generate(self, system, messages, tools, reserve) -> Reply:
        reserve()
        self.requests.append(deepcopy({"system": system, "messages": messages, "tools": tools}))
        return self.script.popleft()


class ModelUnavailable(Exception):
    pass


class Provider:
    """What every provider shares: a few attempts, each one counted against the daily limits."""

    attempts, pause = 2, 0.5
    REST_SECONDS = 30

    def __init__(self, settings: Settings):
        self.settings = settings
        self.resting_until = 0.0

    def request(self, system: str, messages: list[dict], tools: list[dict]) -> Callable[[int], object]:
        """Prepare the call. It is told which attempt this is, counting from 0."""
        raise NotImplementedError

    def read(self, response, used: dict) -> Reply | None:
        """Add the tokens to `used`, then return the reply, or None when there is nothing to use."""
        raise NotImplementedError

    def generate(self, system, messages, tools, reserve) -> Reply:
        """One reply. Only a transient failure or an unusable answer gets another attempt."""
        if time.monotonic() < self.resting_until:
            raise ModelUnavailable("The model did not answer a moment ago.")
        call = self.request(system, messages, tools)
        used = {"input_tokens": 0, "output_tokens": 0}
        heard = False
        for attempt in range(self.attempts):
            reserve()
            try:
                response = call(attempt)
            except Exception as exc:
                # Timeouts, lost connections and sign-in problems each have their own type, and it
                # depends on the HTTP library underneath. Only an API refusal carries a status.
                status = _status(exc)
                heard = heard or status is not None
                logging.getLogger(__name__).warning(
                    "Model call failed type=%s status=%s", type(exc).__name__, status)
                if attempt + 1 == self.attempts or (status is not None and status < 500 and status not in _WORTH_RETRYING):
                    if not heard:
                        # Every attempt hung, up to 45 seconds in all. The next people get basic mode at once.
                        self.resting_until = time.monotonic() + self.REST_SECONDS
                    raise ModelUnavailable("Model service unavailable.") from None
                time.sleep(self.pause)
                continue
            if reply := self.read(response, used):
                return reply
        raise ModelUnavailable("The model returned nothing usable.")


_WORTH_RETRYING = {408, 424, 429}  # timed out, failed while answering, too many requests


def _status(exc: Exception) -> int | None:
    code = getattr(exc, "code", None)
    if not isinstance(code, int):
        response = getattr(exc, "response", None)
        code = response.get("ResponseMetadata", {}).get("HTTPStatusCode") if isinstance(response, dict) else None
    return code


def configured_model(settings: Settings) -> Provider:
    return Bedrock(settings) if settings.bedrock_model else Gemini(settings)


class Bedrock(Provider):
    """Any model with tool use on Amazon Bedrock. Signs in with the machine's own role, not a key."""

    def __init__(self, settings: Settings):
        super().__init__(settings)
        self.regions = [name.strip() for name in settings.bedrock_regions.split(",") if name.strip()]
        self.working = 0
        if len(self.regions) > 1:
            self.attempts, self.pause = len(self.regions), 0

    @cached_property
    def clients(self):
        import boto3
        from botocore.config import Config

        config = Config(
            connect_timeout=5, read_timeout=self.settings.model_timeout_seconds,
            retries={"total_max_attempts": 1}, max_pool_connections=50,
        )
        return [boto3.client("bedrock-runtime", region_name=name, config=config) for name in self.regions]

    def close(self):
        for client in self.__dict__.get("clients", ()):
            client.close()

    def request(self, system, messages, tools):
        body = {
            "modelId": self.settings.bedrock_model, "system": [{"text": system}],
            "messages": _turns(messages), "inferenceConfig": {"maxTokens": 8192},
        }
        if tools:
            body["toolConfig"] = {"tools": [{"toolSpec": {
                "name": tool["name"], "description": tool["description"],
                "inputSchema": {"json": tool["parameters_json_schema"]},
            }} for tool in tools]}
        start = self.working

        def call(attempt):
            # Each region has its own request limit. Stay with the one that answered last.
            place = (start + attempt) % len(self.regions)
            response = self.clients[place].converse(**body)
            self.working = place
            return response

        return call

    def read(self, response, used):
        usage = response["usage"]
        used["input_tokens"] += (usage["inputTokens"] + usage.get("cacheReadInputTokens", 0)
                                 + usage.get("cacheWriteInputTokens", 0))
        used["output_tokens"] += usage["outputTokens"]
        content = response["output"]["message"]["content"]
        for part in content:
            if call := part.get("toolUse"):
                hidden = [p["reasoningContent"] for p in content if "reasoningContent" in p]
                return Reply(tool=call["name"], arguments=call["input"], call_id=call["toolUseId"],
                             signature=hidden[0].get("redactedContent") if hidden else None, **used)
        text = "".join(part.get("text", "") for part in content).strip()
        return Reply(text=text, **used) if text else None


def _turns(messages: list[dict]) -> list[dict]:
    """Bedrock wants the user first and then strictly alternating roles."""
    turns = []

    def add(role, *content):
        if turns and turns[-1]["role"] == role:
            turns[-1]["content"].extend(content)
        elif turns or role == "user":
            turns.append({"role": role, "content": list(content)})

    for message in messages:
        if message["role"] == "tool":
            # The model gets its hidden reasoning back unread, next to the call it led to.
            hidden = message.get("signature")
            reasoning = [{"reasoningContent": {"redactedContent": hidden}}] if hidden else []
            add("assistant", *reasoning, {"toolUse": {
                "toolUseId": message["call_id"], "name": message["name"], "input": message["arguments"]}})
            add("user", {"toolResult": {
                "toolUseId": message["call_id"], "content": [{"json": message["result"]}]}})
        else:
            add(message["role"], {"text": message["text"]})
    return turns


class Gemini(Provider):
    @cached_property
    def client(self):
        from google import genai
        from google.genai import types

        config = self.settings
        http = types.HttpOptions(
            timeout=int(config.model_timeout_seconds * 1000),
            retry_options=types.HttpRetryOptions(attempts=1),
        )
        if config.google_genai_use_vertexai and config.google_cloud_project:
            return genai.Client(
                vertexai=True, project=config.google_cloud_project,
                location=config.google_cloud_location, http_options=http,
            )
        if not config.google_genai_use_vertexai and config.gemini_api_key:
            return genai.Client(
                vertexai=False, api_key=config.gemini_api_key.get_secret_value(), http_options=http,
            )
        raise ModelUnavailable("Model credentials are not configured.")

    def close(self):
        if "client" in self.__dict__:
            self.client.close()

    def request(self, system, messages, tools):
        from google.genai import types

        if not self.settings.gemini_model:
            raise ModelUnavailable("Set BEDROCK_MODEL or GEMINI_MODEL to enable chat.")
        model = self.client.models
        config = types.GenerateContentConfig(
            system_instruction=system,
            automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True),
            tools=[types.Tool(function_declarations=[
                types.FunctionDeclaration(**declaration) for declaration in tools
            ])],
            max_output_tokens=2048,
        )
        contents = _contents(messages)
        return lambda attempt: model.generate_content(
            model=self.settings.gemini_model, contents=contents, config=config)

    def read(self, response, used):
        if usage := response.usage_metadata:
            used["input_tokens"] += usage.prompt_token_count or 0
            used["output_tokens"] += (
                (usage.candidates_token_count or 0) + (usage.thoughts_token_count or 0)
            )
        content = response.candidates[0].content if response.candidates else None
        parts = content.parts or [] if content else []
        for part in parts:
            if call := part.function_call:
                return Reply(
                    tool=call.name, arguments=call.args or {},
                    signature=part.thought_signature, call_id=call.id, **used,
                )
        text = "".join(p.text for p in parts if p.text and not p.thought).strip()
        return Reply(text=text, **used) if text else None


def _contents(messages):
    from google.genai import types

    contents = []
    for message in messages:
        if message["role"] == "tool":
            # Preserve the provider's thought signature across native tool responses.
            name = message["name"]
            call_id = message.get("call_id")
            call = types.FunctionCall(name=name, args=message["arguments"], id=call_id)
            # Gemini expects a signature on every step it is told it took. This value says it has none.
            unsigned = b"skip_thought_signature_validator" if str(call_id).startswith(APP_STEP) else None
            part = types.Part(function_call=call, thought_signature=message.get("signature") or unsigned)
            contents.append(types.Content(role="model", parts=[part]))
            result = types.Part.from_function_response(
                name=name, id=call_id, response=message["result"],
            )
            contents.append(types.Content(role="user", parts=[result]))
        else:
            role = "model" if message["role"] == "assistant" else "user"
            contents.append(types.Content(role=role, parts=[types.Part(text=message["text"])]))
    return contents
