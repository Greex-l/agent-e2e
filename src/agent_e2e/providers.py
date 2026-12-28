"""Small OpenAI-compatible HTTP client with strict endpoint and payload bounds."""

import json
import math
import os
from http.client import HTTPConnection, HTTPSConnection
from urllib.parse import urlsplit

ENV_KINDS = {
    "embedding": ("AE_EMBEDDING_URL", "AE_EMBEDDING_MODEL", "AE_EMBEDDING_API_KEY"),
    "generation": ("AE_GENERATION_URL", "AE_GENERATION_MODEL", "AE_GENERATION_API_KEY"),
    "rerank": ("AE_RERANK_URL", "AE_RERANK_MODEL", "AE_RERANK_API_KEY"),
    "exploration": ("AE_EXPLORATION_URL", "AE_EXPLORATION_MODEL", "AE_EXPLORATION_API_KEY"),
}

DEFAULT_CHAT_MODELS = {
    "generation": "deepseek-v4.1-flash",
    "exploration": "deepseek-v4.1-flash",
}


class OpenAICompatible:
    """Use embeddings, rerank or chat endpoints without adding a provider SDK."""

    # Generated cases contain a Python source string and a YAML plan. 128 tokens
    # can truncate that JSON envelope before it is usable.
    CHAT_MAX_TOKENS = 2048
    MAX_TOOL_CALLS = 8

    def __init__(self, base_url: str, api_key: str = "", timeout: int = 45):
        parsed = urlsplit(base_url.rstrip("/"))
        if (
            not parsed.hostname
            or parsed.username is not None
            or parsed.query
            or parsed.fragment
            or parsed.scheme not in {"https", "http"}
            or (
                parsed.scheme == "http" and parsed.hostname not in {"127.0.0.1", "localhost", "::1"}
            )
        ):
            raise ValueError("Provider URL must use HTTPS or a loopback HTTP endpoint")
        if not 1 <= timeout <= 300:
            raise ValueError("Provider timeout must be between 1 and 300 seconds")
        self.origin = parsed
        self.prefix = parsed.path.rstrip("/")
        self.api_key = api_key
        self.timeout = timeout

    @classmethod
    def from_env(cls, kind: str = "embedding"):
        if kind not in ENV_KINDS:
            raise ValueError("Unknown provider kind")
        url_var, model_var, key_var = ENV_KINDS[kind]
        base = os.getenv(url_var, "")
        model = os.getenv(model_var, "") or DEFAULT_CHAT_MODELS.get(kind, "")
        missing = [name for name, value in ((url_var, base), (model_var, model)) if not value]
        if missing:
            raise ValueError("Set " + " and ".join(missing))
        return cls(base, os.getenv(key_var, os.getenv("AE_API_KEY", ""))), model

    def _post(self, path: str, payload: dict):
        transport = HTTPSConnection if self.origin.scheme == "https" else HTTPConnection
        connection = transport(self.origin.hostname, self.origin.port, timeout=self.timeout)
        try:
            body = json.dumps(payload, ensure_ascii=False).encode()
            if len(body) > 2_000_000:
                raise ValueError("Provider request exceeded 2 MB")
            headers = {"Content-Type": "application/json", "Accept": "application/json"}
            if self.api_key:
                headers["Authorization"] = "Bearer " + self.api_key
            connection.request("POST", self.prefix + path, body, headers)
            response = connection.getresponse()
            raw = response.read(2_000_001)
            if len(raw) > 2_000_000:
                raise ValueError("Provider response exceeded 2 MB")
            if response.status < 200 or response.status >= 300:
                raise RuntimeError(f"Provider request failed with HTTP {response.status}")
            try:
                data = json.loads(raw)
            except json.JSONDecodeError as exc:
                raise RuntimeError("Provider returned invalid JSON") from exc
            if not isinstance(data, dict):
                raise RuntimeError("Provider returned a non-object JSON value")
            return data
        finally:
            connection.close()

    def embeddings(self, texts: list[str], model: str):
        if not texts or len(texts) > 256 or any(not isinstance(text, str) for text in texts):
            raise ValueError("Embedding batches must contain 1 to 256 text strings")
        data = self._post("/embeddings", {"model": model, "input": texts}).get("data")
        if not isinstance(data, list) or len(data) != len(texts):
            raise RuntimeError("Provider returned the wrong number of embeddings")
        vectors: list[list[float] | None] = [None] * len(texts)
        for item in data:
            if not isinstance(item, dict):
                raise RuntimeError("Provider returned an invalid embedding")
            index = item.get("index")
            if type(index) is not int or not 0 <= index < len(texts) or vectors[index] is not None:
                raise RuntimeError("Provider returned invalid embedding indexes")
            vector = item.get("embedding")
            if (
                not isinstance(vector, list)
                or not vector
                or any(
                    isinstance(value, bool)
                    or not isinstance(value, (int, float))
                    or not math.isfinite(value)
                    for value in vector
                )
            ):
                raise RuntimeError("Provider returned an invalid embedding")
            vectors[index] = [float(value) for value in vector]
        if any(vector is None for vector in vectors):
            raise RuntimeError("Provider returned invalid embedding indexes")
        result = [vector for vector in vectors if vector is not None]
        if len({len(vector) for vector in result}) != 1:
            raise RuntimeError("Provider returned inconsistent embedding dimensions")
        return result

    def rerank(self, query: str, documents: list[str], model: str):
        if not isinstance(query, str) or len(query) > 10_000:
            raise ValueError("Rerank query must be a bounded text string")
        if (
            not isinstance(documents, list)
            or not 1 <= len(documents) <= 64
            or any(not isinstance(text, str) or len(text) > 10_000 for text in documents)
        ):
            raise ValueError("Rerank documents must contain 1 to 64 bounded text strings")
        data = self._post(
            "/rerank",
            {
                "model": model,
                "query": query,
                "documents": documents,
                "top_n": len(documents),
            },
        )
        items = data.get("results", data.get("data"))
        if not isinstance(items, list) or not items or len(items) > len(documents):
            raise RuntimeError("Provider returned invalid rerank results")
        seen = set()
        ranked = []
        for item in items:
            if not isinstance(item, dict):
                raise RuntimeError("Provider returned invalid rerank results")
            index = item.get("index")
            score = item.get("relevance_score", item.get("score"))
            if (
                type(index) is not int
                or not 0 <= index < len(documents)
                or index in seen
                or isinstance(score, bool)
                or not isinstance(score, (int, float))
                or not math.isfinite(score)
            ):
                raise RuntimeError("Provider returned invalid rerank results")
            seen.add(index)
            ranked.append((index, float(score)))
        return sorted(ranked, key=lambda pair: (-pair[1], pair[0]))

    def chat(self, messages: list[dict], model: str, json_object: bool = True):
        if not messages or len(messages) > 16:
            raise ValueError("Chat requests must contain 1 to 16 messages")
        payload = {
            "model": model,
            "messages": messages,
            "temperature": 0,
            "max_tokens": self.CHAT_MAX_TOKENS,
        }
        if json_object:
            payload["response_format"] = {"type": "json_object"}
        data = self._post("/chat/completions", payload).get("choices")
        if not isinstance(data, list) or not data or not isinstance(data[0], dict):
            raise RuntimeError("Provider returned no chat choice")
        finish_reason = data[0].get("finish_reason")
        if finish_reason in {"length", "max_tokens"}:
            raise RuntimeError("Provider truncated chat output at the token limit")
        message = data[0].get("message", {})
        content = message.get("content") if isinstance(message, dict) else None
        if not isinstance(content, str) or len(content) > 100_000:
            raise RuntimeError("Provider returned invalid chat content")
        return content

    def chat_tool_calls(self, messages: list[dict], model: str, tools: list[dict]):
        """Return parsed tool calls only. Content and reasoning are never retained."""
        if not messages or len(messages) > 16:
            raise ValueError("Chat requests must contain 1 to 16 messages")
        if not isinstance(tools, list) or not 1 <= len(tools) <= 16:
            raise ValueError("Tool schemas must contain 1 to 16 tools")
        payload = {
            "model": model,
            "messages": messages,
            "temperature": 0,
            "max_tokens": self.CHAT_MAX_TOKENS,
            "tools": tools,
            "tool_choice": "auto",
        }
        data = self._post("/chat/completions", payload).get("choices")
        if not isinstance(data, list) or not data or not isinstance(data[0], dict):
            raise RuntimeError("Provider returned no chat choice")
        finish_reason = data[0].get("finish_reason")
        if finish_reason in {"length", "max_tokens"}:
            raise RuntimeError("Provider truncated chat output at the token limit")
        message = data[0].get("message")
        calls = message.get("tool_calls") if isinstance(message, dict) else None
        if not isinstance(calls, list) or not 1 <= len(calls) <= self.MAX_TOOL_CALLS:
            raise RuntimeError("Provider returned invalid tool calls")
        parsed = []
        for call in calls:
            if not isinstance(call, dict):
                raise RuntimeError("Provider returned invalid tool calls")
            function = call.get("function")
            if not isinstance(function, dict):
                raise RuntimeError("Provider returned invalid tool calls")
            name = function.get("name")
            arguments = function.get("arguments")
            if not isinstance(name, str) or not 1 <= len(name) <= 64:
                raise RuntimeError("Provider returned invalid tool calls")
            if isinstance(arguments, str):
                if len(arguments) > 20_000:
                    raise RuntimeError("Provider returned invalid tool calls")
                try:
                    arguments = json.loads(arguments or "{}")
                except json.JSONDecodeError as exc:
                    raise RuntimeError("Provider returned invalid tool call arguments") from exc
            if not isinstance(arguments, dict):
                raise RuntimeError("Provider returned invalid tool calls")
            parsed.append({"name": name, "arguments": arguments})
        return parsed
