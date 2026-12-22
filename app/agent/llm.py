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


def _contents(messages):
    from google.genai import types

    contents = []
    for message in messages:
        if message["role"] == "tool":
            # Preserve the provider's thought signature across native tool responses.
            name = message["name"]
            call_id = message.get("call_id")
            call = types.FunctionCall(name=name, args=message["arguments"], id=call_id)
            part = types.Part(function_call=call, thought_signature=message.get("signature"))
            contents.append(types.Content(role="model", parts=[part]))
            result = types.Part.from_function_response(
                name=name, id=call_id, response=message["result"],
            )
            contents.append(types.Content(role="user", parts=[result]))
        else:
            role = "model" if message["role"] == "assistant" else "user"
            contents.append(types.Content(role=role, parts=[types.Part(text=message["text"])]))
    return contents


class Gemini:
    def __init__(self, settings: Settings):
        self.settings = settings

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

    def generate(self, system, messages, tools, reserve) -> Reply:
        """One reply. A transient failure or an unusable answer gets a single second attempt."""
        from google.genai import types

        if not self.settings.gemini_model:
            raise ModelUnavailable("Set GEMINI_MODEL to enable chat.")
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
        used = {"input_tokens": 0, "output_tokens": 0}
        for attempt in range(2):
            reserve()
            try:
                response = model.generate_content(
                    model=self.settings.gemini_model, contents=contents, config=config,
                )
            except Exception as exc:
                # Timeouts, lost connections and sign-in problems each have their own type, and it
                # depends on the HTTP library underneath. Only an API refusal carries a code.
                logging.getLogger(__name__).warning("Model call failed type=%s", type(exc).__name__)
                code = getattr(exc, "code", None)
                if attempt or (isinstance(code, int) and code != 429 and code < 500):
                    raise ModelUnavailable("Model service unavailable.") from None
                time.sleep(0.5)
                continue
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
            if text:
                return Reply(text=text, **used)
        raise ModelUnavailable("The model returned nothing usable twice.")
