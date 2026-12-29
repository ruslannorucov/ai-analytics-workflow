"""Models behind the OpenAI format: a company's own model on its own servers.

Most programs that serve a model (vLLM, Ollama, LM Studio, llama.cpp, LiteLLM and other gateways) answer
POST <base url>/chat/completions the way OpenAI does. This is a small client of that one call, not OpenAI's
SDK: the SDK and its LangChain class follow OpenAI's own service, and LangChain advises against them for
other servers. It has the one method LlmClient needs, so nothing else knows which provider answers.

How the answer becomes JSON (LLM_ANSWER_FORMAT), because servers differ in what they can do:

    json_schema  the server lets the model write only JSON of the given schema (vLLM, Ollama, llama.cpp)
    json_object  the server lets it write only JSON; the schema is in the prompt
    text         nothing is asked of the server; the schema is in the prompt

The schema is in the prompt in every case: what a server only enforces, the model cannot read, and the
descriptions of the fields are part of the instructions of an agent. Pydantic checks every answer.
"""

import json
import logging
import random
import re
import ssl
import time
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any, Literal

import httpx2
from langchain_core.messages import AIMessage, BaseMessage
from langchain_core.messages.ai import UsageMetadata
from pydantic import BaseModel, ValidationError

logger = logging.getLogger(__name__)

AnswerFormat = Literal["json_schema", "json_object", "text"]
ROLES = {"system": "system", "human": "user", "ai": "assistant"}
RETRIED = {429, 500, 502, 503, 504}
LONGEST_WAIT = 30.0  # seconds between two tries
CHARACTERS_PER_TOKEN = 3  # a careful guess, only for a server that does not count

_THOUGHTS = re.compile(r"^.*</think>", re.DOTALL)  # some servers leave the thinking of a model in its answer


class ModelServerError(Exception):
    """The server refused the call. The text starts with the status ("HTTP 429 ..."), which limits.py reads."""


class OpenAiFormatModel:
    def __init__(self, base_url: str, model: str, *, api_key: str | None = None, temperature: float = 0.0,
                 max_output_tokens: int = 8192, answer_format: AnswerFormat = "json_schema",
                 extra_body: Mapping[str, Any] | None = None, timeout: float = 180, max_retries: int = 4,
                 ca_file: Path | None = None, transport: httpx2.BaseTransport | None = None):
        self.model = model
        self._options = {"temperature": temperature, "max_tokens": max_output_tokens, **(extra_body or {})}
        self._answer_format = answer_format
        self._max_retries = max_retries
        self._client = httpx2.Client(
            base_url=base_url.rstrip("/") + "/",
            headers={"Authorization": f"Bearer {api_key}"} if api_key else {},
            timeout=httpx2.Timeout(timeout, connect=10),
            verify=_trusting(ca_file) if ca_file else True,
            transport=transport,
        )

    def with_structured_output(self, schema: type[BaseModel], *, method: str = "json_schema",
                               include_raw: bool = True) -> "_StructuredCall":
        """As the LangChain models have it. `method` is what the caller prefers; LLM_ANSWER_FORMAT decides."""
        return _StructuredCall(self, schema)

    def answer(self, messages: Sequence[BaseMessage], schema: type[BaseModel]) -> AIMessage:
        """One answer, as the model wrote it, without its thinking."""
        shape = schema.model_json_schema()
        sent = [{"role": ROLES[message.type], "content": message.text or "(no answer)"} for message in messages]
        sent[0]["content"] += (
            "\n\nAnswer with one JSON object and nothing else. It must match this JSON schema:\n"
            + json.dumps(shape, ensure_ascii=False, separators=(",", ":"))
        )
        body: dict[str, Any] = {"model": self.model, "messages": sent, **self._options}
        if self._answer_format == "json_schema":
            body["response_format"] = {"type": "json_schema", "json_schema": {"name": schema.__name__, "schema": shape}}
        elif self._answer_format == "json_object":
            body["response_format"] = {"type": "json_object"}

        reply = self._post(body)
        try:
            content = reply["choices"][0]["message"].get("content") or ""
        except (KeyError, IndexError, TypeError, AttributeError):
            raise ModelServerError(f"The answer is not in the OpenAI format: {str(reply)[:300]}") from None
        return AIMessage(_THOUGHTS.sub("", content).strip(), usage_metadata=_usage(reply.get("usage"), sent, content))

    def _post(self, body: dict[str, Any]) -> dict[str, Any]:
        for attempt in range(self._max_retries + 1):
            last = attempt == self._max_retries
            try:
                response = self._client.post("chat/completions", json=body)
            except httpx2.TimeoutException as exc:
                # Not again: the server may still be writing the first answer, and a second one makes it slower.
                raise ModelServerError(f"No answer in time from {self._client.base_url}: {exc!r}") from exc
            except httpx2.TransportError as exc:
                if last:
                    raise ModelServerError(f"{self._client.base_url} cannot be reached: {exc}") from exc
                wait = _wait(attempt)
            else:
                if response.is_success:
                    try:
                        return response.json()
                    except ValueError:
                        raise ModelServerError(f"The answer is not JSON: {response.text[:300]!r}") from None
                refusal = f"HTTP {response.status_code} from {response.url}: {response.text[:1000]}"
                if last or response.status_code not in RETRIED:
                    raise ModelServerError(refusal)
                wait = _wait(attempt, response.headers.get("retry-after"))
                logger.info("%s; trying again in %.1f s", refusal[:200], wait)
            time.sleep(wait)
        raise AssertionError("unreachable")  # the last try returns or raises


class _StructuredCall:
    """What with_structured_output returns: invoke() with the answer, its parsed form, or why it does not fit."""

    def __init__(self, model: OpenAiFormatModel, schema: type[BaseModel]):
        self._model = model
        self._schema = schema

    def invoke(self, messages: Sequence[BaseMessage]) -> dict[str, Any]:
        raw = self._model.answer(messages, self._schema)
        try:
            return {"raw": raw, "parsed": self._schema.model_validate_json(_json_in(raw.text)), "parsing_error": None}
        except ValidationError as exc:
            return {"raw": raw, "parsed": None, "parsing_error": exc}


def _json_in(text: str) -> str:
    """The JSON object of an answer that may have words or a ```json fence around it."""
    start, end = text.find("{"), text.rfind("}")
    return text[start:end + 1] if 0 <= start < end else text


def _usage(counted: object, sent: list[dict[str, str]], content: str) -> UsageMetadata:
    """The tokens of the call. The limits of a run and of a day depend on them, so they are never zero."""
    counted = counted if isinstance(counted, dict) else {}
    asked = counted.get("prompt_tokens") or sum(len(m["content"]) for m in sent) // CHARACTERS_PER_TOKEN + 1
    written = counted.get("completion_tokens") or len(content) // CHARACTERS_PER_TOKEN + 1
    return UsageMetadata(input_tokens=asked, output_tokens=written, total_tokens=asked + written)


def _wait(attempt: int, retry_after: str | None = None) -> float:
    """Seconds before the next try: what the server asks for, or 1, 2, 4 ... with a little chance in it."""
    if retry_after and retry_after.isdigit():
        return min(float(retry_after), LONGEST_WAIT)
    return min(2.0 ** attempt * random.uniform(0.8, 1.2), LONGEST_WAIT)


def _trusting(ca_file: Path) -> ssl.SSLContext:
    """The usual certificates and those of the file: a company signs the names of its own network itself."""
    context = ssl.create_default_context()
    context.load_verify_locations(cafile=ca_file)
    return context
