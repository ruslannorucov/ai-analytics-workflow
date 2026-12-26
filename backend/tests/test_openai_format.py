"""The model behind the OpenAI format (app/llm/openai_format.py), against a server played by the tests."""

import json

import httpx2
import pytest
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage
from pydantic import BaseModel, Field

from app.config import ConfigError, load_settings
from app.llm import LlmCallError, LlmClient, LlmOutputError, TokenBudget, create_chat_model
from app.llm import openai_format
from app.llm.errors import LlmConfigError
from app.llm.openai_format import OpenAiFormatModel

BASE = {"analytics_database_url": "postgresql://a:b@h/db", "app_database_url": "postgresql://a:b@h/db"}


class Answer(BaseModel):
    value: int = Field(ge=0, description="How many loans.")


class Server:
    """Answers with the given replies, in order: a text, a status, a (status, headers), a body or an error."""

    def __init__(self, *replies):
        self.replies = list(replies)
        self.requests: list[httpx2.Request] = []

    def __call__(self, request: httpx2.Request) -> httpx2.Response:
        self.requests.append(request)
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        if isinstance(reply, int):
            return httpx2.Response(reply, text="refused")
        if isinstance(reply, tuple):
            return httpx2.Response(reply[0], headers=reply[1], text="refused")
        if isinstance(reply, str):
            reply = {"choices": [{"message": {"role": "assistant", "content": reply}}],
                     "usage": {"prompt_tokens": 40, "completion_tokens": 10}}
        return httpx2.Response(200, json=reply)

    @property
    def bodies(self) -> list[dict]:
        return [json.loads(request.content) for request in self.requests]


@pytest.fixture(autouse=True)
def waits(monkeypatch):
    """No test waits; the seconds between the tries are collected."""
    seconds: list[float] = []
    monkeypatch.setattr(openai_format.time, "sleep", seconds.append)
    return seconds


def _model(server, **options) -> OpenAiFormatModel:
    return OpenAiFormatModel("https://models.example.internal/v1/", "own-model", transport=httpx2.MockTransport(server), **options)


def _client(server, **options) -> LlmClient:
    budget = TokenBudget(max_tokens_per_run=10_000, daily_token_limit=10_000)
    return LlmClient(_model(server, **options), budget, model_name="own-model")


def _ask(client: LlmClient) -> Answer:
    return client.structured("insight", Answer, system="You count.", user="How many?")


def test_asks_the_way_openai_defines_it():
    server = Server('{"value": 7}')
    client = _client(server, api_key="secret", extra_body={"chat_template_kwargs": {"enable_thinking": False}})
    assert _ask(client) == Answer(value=7)
    request, body = server.requests[0], server.bodies[0]
    assert str(request.url) == "https://models.example.internal/v1/chat/completions"
    assert request.headers["Authorization"] == "Bearer secret"
    assert body["model"] == "own-model" and body["temperature"] == 0 and body["max_tokens"] == 8192
    assert body["chat_template_kwargs"] == {"enable_thinking": False}
    assert body["response_format"]["json_schema"] == {"name": "Answer", "schema": Answer.model_json_schema()}
    assert [message["role"] for message in body["messages"]] == ["system", "user"]
    assert "How many loans." in body["messages"][0]["content"]  # the model reads what a field means
    assert client.usage_for("insight").total_tokens == 50


def test_a_server_without_a_key_gets_no_header():
    server = Server('{"value": 7}')
    _ask(_client(server))
    assert "Authorization" not in server.requests[0].headers


@pytest.mark.parametrize("answer_format, expected", [("json_object", {"type": "json_object"}), ("text", None)])
def test_servers_that_cannot_enforce_a_schema(answer_format, expected):
    server = Server('{"value": 7}')
    assert _ask(_client(server, answer_format=answer_format)).value == 7
    assert server.bodies[0].get("response_format") == expected


@pytest.mark.parametrize("text", [
    'Here it is:\n```json\n{"value": 7}\n```\nAnything else?',
    '<think>Maybe {"value": 1}? No.</think>\n{"value": 7}',
    'thinking without its first tag </think>{"value": 7}',
])
def test_finds_the_json_in_what_a_model_writes_around_it(text):
    assert _ask(_client(Server(text), answer_format="text")).value == 7


def test_an_answer_that_does_not_fit_is_asked_again_with_the_reason():
    server = Server('{"value": -1}', '{"value": 7}')
    client = _client(server)
    assert _ask(client).value == 7
    again = server.bodies[1]["messages"]
    assert [message["role"] for message in again] == ["system", "user", "assistant", "user"]
    assert again[2]["content"] == '{"value": -1}' and "greater than or equal to 0" in again[3]["content"]
    assert client.usage_for("insight").total_tokens == 100


def test_an_empty_answer_is_an_answer_that_does_not_fit():
    empty = {"choices": [{"message": {"content": None}, "finish_reason": "length"}]}
    server = Server(empty, empty)
    with pytest.raises(LlmOutputError):
        _ask(_client(server))
    assert server.bodies[1]["messages"][2]["content"]  # servers refuse an empty message


def test_tokens_are_estimated_when_the_server_does_not_count():
    client = _client(Server({"choices": [{"message": {"content": '{"value": 7}'}}]}))
    _ask(client)
    usage = client.usage_for("insight")
    assert usage.input_tokens > 50 and usage.output_tokens > 0


def test_a_busy_server_is_asked_again_after_the_time_it_names(waits):
    server = Server((429, {"Retry-After": "7"}), 503, httpx2.ConnectError("refused"), '{"value": 7}')
    assert _ask(_client(server)).value == 7
    assert waits[0] == 7 and 1 < waits[1] < waits[2] < 5


@pytest.mark.parametrize("status, message", [(429, "rate limit is reached"), (503, "overloaded")])
def test_a_server_that_stays_busy_gets_the_usual_message(status, message):
    with pytest.raises(LlmCallError, match=message):
        _ask(_client(Server(status, status), max_retries=1))


def test_other_refusals_and_timeouts_are_not_repeated(waits):
    for reply in (400, 401, 404, httpx2.ReadTimeout("slow"), {"error": "not in the format"}):
        server = Server(reply)
        with pytest.raises(LlmCallError, match=r"^The own-model call failed \(ref [0-9a-f]{8}\)\.$"):
            _ask(_client(server))
        assert len(server.requests) == 1
    assert waits == []


def test_messages_keep_their_roles():
    server = Server('{"value": 7}')
    _model(server).answer([SystemMessage("s"), HumanMessage("u"), AIMessage("a"), HumanMessage("again")], Answer)
    assert [message["role"] for message in server.bodies[0]["messages"]] == ["system", "user", "assistant", "user"]


def test_settings_of_an_own_model(tmp_path):
    with pytest.raises(ConfigError, match="LLM_MODEL"):
        load_settings(**BASE, llm_provider="openai_format", llm_base_url="http://models:8000/v1")
    without = load_settings(**BASE, llm_provider="openai_format", llm_model="own-model", gemini_api_key="g")
    assert not without.has_model  # the key of Google does not count here
    with pytest.raises(LlmConfigError, match="LLM_BASE_URL"):
        create_chat_model(without)
    settings = load_settings(**BASE, llm_provider="openai_format", llm_model="own-model",
                             llm_base_url="http://models:8000/v1", llm_api_key="secret")
    assert settings.has_model and "secret" not in repr(settings)
    assert create_chat_model(settings).model == "own-model"
    with pytest.raises(ConfigError, match="LLM_CA_FILE"):
        load_settings(**BASE, llm_ca_file=str(tmp_path / "missing.pem"))


def test_trusts_the_certificate_of_a_company(tmp_path):
    import certifi

    one = certifi.contents().split("-----END CERTIFICATE-----")[0] + "-----END CERTIFICATE-----\n"
    file = tmp_path / "company.pem"
    file.write_text(one)
    assert OpenAiFormatModel("https://models.example.internal/v1", "own-model", ca_file=file)
