# The AI model

The agents never know which model answers. Everything goes through `app/llm/`, and `LLM_PROVIDER` decides:

| `LLM_PROVIDER` | For | Settings |
|---|---|---|
| `google_genai` (default) | Google Gemini | `GEMINI_API_KEY`, `LLM_MODEL` |
| `openai_format` | any server that speaks the OpenAI format: a company's own model | `LLM_BASE_URL`, `LLM_MODEL`, `LLM_API_KEY` when the server wants one |

One installation has one provider. The other models people may choose (`LLM_ALLOWED_MODELS`) and the ones a call
moves to when a model is busy (`LLM_FALLBACK_MODELS`) are models of the same provider. So with `openai_format`
no question and no row ever goes to Google.

## The OpenAI format

`POST <base url>/chat/completions` is OpenAI's own interface, and it became the common language of model servers:
vLLM, Ollama, LM Studio, llama.cpp and gateways such as LiteLLM all have it. The address is given up to `/v1`:

```
LLM_PROVIDER=openai_format
LLM_BASE_URL=https://models.example.internal/v1
LLM_MODEL=qwen3-32b
LLM_API_KEY=...                   # only when the server wants one
```

[openai_format.py](../backend/app/llm/openai_format.py) is a small client of this one call. It uses the HTTP library
the project already has. OpenAI's SDK is not used: it follows OpenAI's own service, and LangChain advises against
its class for other servers.

| Setting | Default | |
|---|---|---|
| `LLM_ANSWER_FORMAT` | `json_schema` | How the answer becomes JSON, see below. |
| `LLM_EXTRA_BODY` | none | JSON with more fields for every call. To switch off the thinking of a Qwen model on vLLM: `{"chat_template_kwargs": {"enable_thinking": false}}`. |
| `LLM_CA_FILE` | none | The certificate of the company's own authority, when it signed that of the server. |
| `LLM_TIMEOUT_SECONDS` | `180` | An answer that takes longer fails, and is not asked for again. |
| `LLM_MAX_OUTPUT_TOKENS` | `8192` | Sent as `max_tokens`. The thinking of a model counts. |
| `LLM_PRICES` | none | An own model has no price, so runs show no cost, unless one is set here. |

**How the answer becomes JSON.** An agent needs an object of a fixed shape, not a text. Servers differ in how far
they can help:

- `json_schema`: the model can only write JSON of the given schema. Best; vLLM, Ollama and llama.cpp have it.
- `json_object`: the model can only write JSON.
- `text`: no help from the server.

The schema is in the prompt in all three cases, Pydantic checks every answer, and one that does not fit is asked for
once more with the reason. Thinking between `<think>` tags is removed.

## Does it work?

```
python scripts/check_model.py       # in an installation: ./analytics.sh check-model
```

asks the model for the plan of a made-up question, tries every `LLM_ANSWER_FORMAT`, shows the time and what
the server said when it refused.

What to know about the model:

- **Context**: at least 16,000 tokens for one call, 32,000 is comfortable. A prompt holds the descriptions of the views, the
  rules of the data source and up to 50 rows of each result. Some servers cut a longer prompt without
  saying so. **Ollama's own default can be too small**: set `OLLAMA_CONTEXT_LENGTH=32768`.
- **Quality**: the agents write SQL and explain numbers. The guard, the approval by a person and the number check
  catch wrong SQL and invented numbers, but they do not make a small model a good analyst. Compare models with
  `scripts/run_evals.py` ([evaluation.md](evaluation.md)); it uses the same settings.
- **Speed**: an analysis makes 3 or 4 calls. On a server with a graphics card that is seconds; on a processor alone,
  many minutes.

## Tests

[test_openai_format.py](../backend/tests/test_openai_format.py) plays the server: format, retries, refusals,
answers with words around the JSON, missing token counts.
