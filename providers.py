"""Which model service the agent talks to, chosen in .env.

The agent loop is written for the Anthropic Messages API: it calls
client.messages.create(...) and reads stop_reason and content blocks back.

- MODEL_PROVIDER=anthropic (default): the official Anthropic client. Works for Claude,
  and for Ollama, which speaks the same API.
- MODEL_PROVIDER=openai: an adapter for services that speak the OpenAI Chat Completions
  API instead, like Gemini. It looks like the Anthropic client from the outside, and
  translates each request and response between the two shapes, so the agent loop,
  the tools and the API don't change.

embed() at the end turns text into vectors for the policy search. It always uses Gemini,
whichever model the agent talks to.
"""

import json
import os
from types import SimpleNamespace

import anthropic
import httpx
import openai

from models import EMBEDDING_SIZE  # the length of the column the vectors are saved in

# Errors that mean "the model service failed", from either client. Callers catch these.
MODEL_ERRORS = (anthropic.APIStatusError, anthropic.APIConnectionError,
                openai.APIStatusError, openai.APIConnectionError)
AUTH_ERRORS = (anthropic.AuthenticationError, openai.AuthenticationError)


def make_client():
    """Build the client .env asks for."""
    if os.environ.get("MODEL_PROVIDER", "anthropic") == "openai":
        return OpenAICompatibleClient(
            base_url=os.environ["OPENAI_BASE_URL"],
            api_key=os.environ.get("OPENAI_API_KEY") or os.environ.get("GEMINI_API_KEY"),
        )
    return anthropic.Anthropic()  # reads ANTHROPIC_API_KEY and ANTHROPIC_BASE_URL itself


def _field(block, name, default=None):
    """History blocks are SDK objects, our own SimpleNamespace blocks, or plain dicts."""
    if isinstance(block, dict):
        return block.get(name, default)
    return getattr(block, name, default)


class OpenAICompatibleClient:
    """Looks like anthropic.Anthropic() to the agent loop; talks OpenAI to the service."""

    def __init__(self, base_url, api_key):
        self._client = openai.OpenAI(base_url=base_url, api_key=api_key)
        self.messages = self  # so the agent can call client.messages.create(...)

    # --- Anthropic request -> OpenAI request ---------------------------------------------

    @staticmethod
    def _tools(tools):
        return [{"type": "function",
                 "function": {"name": t["name"], "description": t["description"],
                              "parameters": t["input_schema"]}}
                for t in tools]

    @staticmethod
    def _messages(system, messages):
        out = [{"role": "system", "content": system}]
        for message in messages:
            content = message["content"]
            if message["role"] == "user":
                if isinstance(content, str):
                    out.append({"role": "user", "content": content})
                    continue
                # A list from a user turn holds tool results: one "tool" message each.
                for block in content:
                    if _field(block, "type") == "tool_result":
                        out.append({"role": "tool", "tool_call_id": _field(block, "tool_use_id"),
                                    "content": _field(block, "content")})
                continue

            text = "\n".join(_field(b, "text") for b in content if _field(b, "type") == "text")
            calls = []
            for block in content:
                if _field(block, "type") != "tool_use":
                    continue
                call = {"id": _field(block, "id"), "type": "function",
                        "function": {"name": _field(block, "name"),
                                     "arguments": json.dumps(_field(block, "input"), ensure_ascii=False)}}
                # Gemini signs its tool calls; the signature must come back unchanged or
                # the next tool call can fail. It travels in "extra_content".
                if _field(block, "extra_content"):
                    call["extra_content"] = _field(block, "extra_content")
                calls.append(call)
            assistant = {"role": "assistant", "content": text or None}
            if calls:
                assistant["tool_calls"] = calls
            out.append(assistant)
        return out

    # --- OpenAI response -> Anthropic response ------------------------------------------

    @staticmethod
    def _response(completion):
        choice = completion.choices[0]
        message = choice.message
        content = []
        if message.content:
            content.append(SimpleNamespace(type="text", text=message.content))
        for call in message.tool_calls or []:
            try:
                arguments = json.loads(call.function.arguments or "{}")
            except json.JSONDecodeError:
                arguments = {}  # the tool then fails with a clear error the model can read
            extra = (call.model_extra or {}).get("extra_content")
            content.append(SimpleNamespace(type="tool_use", id=call.id, name=call.function.name,
                                           input=arguments, extra_content=extra))

        if message.tool_calls:
            stop_reason = "tool_use"
        else:
            stop_reason = {"length": "max_tokens",
                           "content_filter": "refusal"}.get(choice.finish_reason, "end_turn")
        return SimpleNamespace(stop_reason=stop_reason, content=content)

    def create(self, *, model, max_tokens, system, tools, messages, **ignored):
        """Same call as anthropic's messages.create. Anthropic-only options such as
        thinking and output_config have no OpenAI equivalent here, so they are ignored."""
        # No tools (e.g. the eval judge): leave the field out, an empty list can be refused.
        extra = {"tools": self._tools(tools)} if tools else {}
        completion = self._client.chat.completions.create(
            model=model,
            max_tokens=max_tokens,
            messages=self._messages(system, messages),
            **extra,
        )
        return self._response(completion)


# --- Embeddings: text -> numbers that describe its meaning ------------------------------

GEMINI_URL = "https://generativelanguage.googleapis.com/v1beta/models"


class EmbeddingError(Exception):
    """Gemini didn't return the vectors."""


def embedding_model():
    """The model embed() uses. Saved next to every vector it makes."""
    return os.environ.get("EMBEDDING_MODEL", "gemini-embedding-2")


def embed(texts, kind, titles=None):
    """Turn each text into a list of EMBEDDING_SIZE numbers, in the same order.

    kind says what the texts are for, so a question lands near its ANSWER and not just
    near similar sentences:
        "document"  a text we save, to be found later (titles: its heading, one per text)
        "query"     a question we search with now

    All the texts go in one request. Compare the vectors by cosine distance, and only
    with vectors from the same model: another model's numbers mean something else.
    """
    if kind not in ("document", "query"):
        raise ValueError(f"kind must be 'document' or 'query', not {kind!r}")
    if not texts:
        return []
    if not os.environ.get("GEMINI_API_KEY"):
        raise EmbeddingError("GEMINI_API_KEY is not set")
    model = embedding_model()
    titles = titles or ["none"] * len(texts)

    requests = []
    for title, text in zip(titles, texts, strict=True):
        request = {"model": f"models/{model}", "outputDimensionality": EMBEDDING_SIZE}
        if model == "gemini-embedding-001":  # this one takes the kind as a field
            request["taskType"] = "RETRIEVAL_DOCUMENT" if kind == "document" else "QUESTION_ANSWERING"
            if kind == "document" and title != "none":
                request["title"] = title
        elif kind == "document":             # the newer one reads it from the text itself
            text = f"title: {title} | text: {text}"
        else:
            text = f"task: question answering | query: {text}"
        request["content"] = {"parts": [{"text": text}]}
        requests.append(request)

    # batchEmbedContents, not embedContent: given several texts, embedContent may merge
    # them into ONE vector with gemini-embedding-2. This one answers each text separately.
    try:
        response = httpx.post(f"{GEMINI_URL}/{model}:batchEmbedContents",
                              headers={"x-goog-api-key": os.environ["GEMINI_API_KEY"]},
                              json={"requests": requests}, timeout=60)
        response.raise_for_status()
    except httpx.HTTPStatusError as error:
        raise EmbeddingError(f"{model}: HTTP {error.response.status_code} "
                             f"{error.response.text[:300]}") from error
    except httpx.HTTPError as error:
        raise EmbeddingError(f"{model}: {error!r}") from error

    vectors = [item["values"] for item in response.json()["embeddings"]]
    if len(vectors) != len(texts) or any(len(v) != EMBEDDING_SIZE for v in vectors):
        raise EmbeddingError(f"{model}: sent {len(texts)} text(s), got {len(vectors)} vector(s) "
                             f"of length {sorted({len(v) for v in vectors})}")
    return vectors
