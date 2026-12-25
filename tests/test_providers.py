import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread
from uuid import uuid4

import numpy as np
import pytest

from agent_e2e.providers import OpenAICompatible
from agent_e2e.remote_index import EmbeddingLibrary


def test_openai_compatible_embeddings_and_chat():
    token = uuid4().hex
    seen = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            seen.append((self.path, self.headers.get("Authorization")))
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            if self.path.endswith("/embeddings"):
                result = {
                    "data": [
                        {"index": i, "embedding": [float(i + 1), 1.0]}
                        for i, _ in enumerate(body["input"])
                    ]
                }
            else:
                result = {"choices": [{"message": {"content": '{"target":"buy-print"}'}}]}
            encoded = json.dumps(result).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(encoded)))
            self.end_headers()
            self.wfile.write(encoded)

        def log_message(self, *_):
            pass

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        worker = Thread(target=server.serve_forever, args=(0.02,), daemon=True)
        worker.start()
        try:
            client = OpenAICompatible(f"http://127.0.0.1:{server.server_port}/v1", token, timeout=3)
            assert client.embeddings(["one", "two"], "Qwen3-Embedding-4B")[1] == [2.0, 1.0]
            assert json.loads(
                client.chat(
                    [{"role": "user", "content": "choose"}],
                    "deepseek-v4.1-flash",
                    json_object=False,
                )
            ) == {"target": "buy-print"}
            assert seen == [
                ("/v1/embeddings", f"Bearer {token}"),
                ("/v1/chat/completions", f"Bearer {token}"),
            ]
        finally:
            server.shutdown()
            worker.join()


def test_chat_rejects_truncated_json_response():
    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            self.rfile.read(int(self.headers["Content-Length"]))
            encoded = json.dumps(
                {"choices": [{"finish_reason": "length", "message": {"content": "{"}}]}
            ).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(encoded)))
            self.end_headers()
            self.wfile.write(encoded)

        def log_message(self, *_):
            pass

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        worker = Thread(target=server.serve_forever, args=(0.02,), daemon=True)
        worker.start()
        try:
            with pytest.raises(RuntimeError, match="truncated"):
                OpenAICompatible(f"http://127.0.0.1:{server.server_port}").chat(
                    [{"role": "user", "content": "case"}], "demo"
                )
        finally:
            server.shutdown()
            worker.join()


def test_provider_rejects_public_http_and_bad_payloads():
    with pytest.raises(ValueError):
        OpenAICompatible("http://example.invalid/v1")
    with pytest.raises(ValueError):
        OpenAICompatible("https://example.invalid/v1?token=hidden")


def test_embedding_index_round_trip(tmp_path):
    notes = tmp_path / "notes"
    notes.mkdir()
    (notes / "one.md").write_text(
        "# Button\nUse buy-print for the catalog button.", encoding="utf-8"
    )
    (notes / "two.md").write_text("# Basket\nClean an owned basket after a test.", encoding="utf-8")

    class FakeClient:
        def embeddings(self, texts, model):
            return [[1.0, 0.0] if "button" in text.lower() else [0.0, 1.0] for text in texts]

    index = EmbeddingLibrary.build(notes, FakeClient(), "Qwen3-Embedding-4B")
    path = tmp_path / "remote.npz"
    index.save(path)
    loaded = EmbeddingLibrary.read(path)
    results = loaded.search("button", 1, FakeClient())
    assert results[0]["file"] == "one.md"
    assert results[0]["cosine"] > 0.99
    assert np.isfinite(loaded.embeddings).all()


def test_embedding_search_keeps_multiple_chunks_from_one_file(tmp_path):
    notes = tmp_path / "notes"
    notes.mkdir()
    (notes / "guide.md").write_text(
        "# Buttons\n"
        + "buy-print is the stable button.\n" * 80
        + "\n# Cleanup\n"
        + "delete the owned basket after the test.\n" * 80,
        encoding="utf-8",
    )

    class FakeClient:
        def embeddings(self, texts, model):
            return [[1.0, 0.0] if "button" in text.lower() else [0.0, 1.0] for text in texts]

    index = EmbeddingLibrary.build(notes, FakeClient(), "demo")
    assert len(index.docs) > 1
    result = index.search("button", 3, FakeClient())
    assert result and all(item["file"] == "guide.md" for item in result)
    assert len({(item["file"], item["line"]) for item in result}) == len(result)
