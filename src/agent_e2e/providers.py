"""Small OpenAI-compatible HTTP client with strict endpoint and payload bounds."""

import json
import math
import os
from http.client import HTTPConnection, HTTPSConnection
from urllib.parse import urlsplit


class OpenAICompatible:
    """Use an embeddings or chat endpoint without adding a provider SDK."""

    # Generated cases contain a Python source string and a YAML plan. 128 tokens
    # can truncate that JSON envelope before it is usable.
    CHAT_MAX_TOKENS = 2048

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
        if kind not in {"embedding", "generation"}:
            raise ValueError("Unknown provider kind")
        base = os.getenv("AE_EMBEDDING_URL" if kind == "embedding" else "AE_GENERATION_URL", "")
        model = os.getenv(
            "AE_EMBEDDING_MODEL" if kind == "embedding" else "AE_GENERATION_MODEL", ""
        )
        if not base or not model:
            raise ValueError(f"Set AE_{kind.upper()}_URL and AE_{kind.upper()}_MODEL")
        key_name = "AE_EMBEDDING_API_KEY" if kind == "embedding" else "AE_GENERATION_API_KEY"
        return cls(base, os.getenv(key_name, os.getenv("AE_API_KEY", ""))), model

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
        vectors = []
        for item in sorted(data, key=lambda item: item.get("index", -1)):
            vector = item.get("embedding") if isinstance(item, dict) else None
            if (
                not isinstance(vector, list)
                or not vector
                or any(
                    not isinstance(value, (int, float)) or not math.isfinite(value)
                    for value in vector
                )
            ):
                raise RuntimeError("Provider returned an invalid embedding")
            vectors.append([float(value) for value in vector])
        if len({len(vector) for vector in vectors}) != 1:
            raise RuntimeError("Provider returned inconsistent embedding dimensions")
        return vectors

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
