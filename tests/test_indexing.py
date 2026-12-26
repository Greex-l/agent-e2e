import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Thread

import pytest

from agent_e2e.cli import main
from agent_e2e.remote_index import EmbeddingLibrary
from agent_e2e.retrieval import Library, index_status, manifest_path


def _notes(root):
    root.mkdir(parents=True)
    (root / "guide.md").write_text(
        "# Buttons\nbuy-print is the stable button.\n"
        "# Cleanup\ndelete the owned basket after the test.\n"
        "# Offers\nPAPER10 keeps the total at $36.00.\n",
        encoding="utf-8",
    )
    return root


class CountingClient:
    def __init__(self, *, fail_after=None, dimensions=None):
        self.texts = []
        self.calls = 0
        self.fail_after = fail_after
        self.dimensions = dimensions

    def embeddings(self, texts, model):
        self.calls += 1
        if self.fail_after is not None and self.calls > self.fail_after:
            raise RuntimeError("simulated interruption")
        self.texts.extend(texts)
        dim = self.dimensions(self.calls) if self.dimensions else 2
        return [
            [1.0 if "clean" in text.lower() else 0.0, 1.0][:dim] + [0.0] * max(0, dim - 2)
            for text in texts
        ]


def test_lexical_manifest_sidecar_and_stale_detection(tmp_path):
    notes = _notes(tmp_path / "notes")
    path = tmp_path / "knowledge.npz"
    library = Library.build(notes)
    library.save(path)
    assert manifest_path(path).is_file()
    manifest = json.loads(manifest_path(path).read_text(encoding="utf-8"))
    assert manifest["kind"] == "lexical" and manifest["chunks"] == len(library.docs)
    assert len(manifest["corpus_fingerprint"]) == 16
    assert index_status(path, notes)["fresh"] is True
    assert index_status(path)["fresh"] is True
    _ = Library.read(path)
    guide = notes / "guide.md"
    guide.write_text(guide.read_text(encoding="utf-8") + "\nNew line.\n", encoding="utf-8")
    status = index_status(path, notes)
    assert status["fresh"] is False and "corpus-changed" in status["reasons"]
    Library.build(notes).save(path)
    assert index_status(path, notes)["fresh"] is True


def test_embedding_incremental_rebuild_reuses_unchanged_chunks(tmp_path):
    notes = _notes(tmp_path / "notes")
    path = tmp_path / "embed.npz"
    first = CountingClient()
    index = EmbeddingLibrary.build(notes, first, "embed-a", batch_size=2)
    index.save(path)
    assert len(first.texts) == 3
    assert index.manifest["embedded_chunks"] == 3 and index.manifest["reused_chunks"] == 0

    guide = notes / "guide.md"
    guide.write_text(
        guide.read_text(encoding="utf-8").replace("stable button", "stable renamed button"),
        encoding="utf-8",
    )
    assert "corpus-changed" in index_status(path, notes, "embed-a")["reasons"]
    second = CountingClient()
    rebuilt = EmbeddingLibrary.build(notes, second, "embed-a", batch_size=1, existing=path)
    assert len(second.texts) == 1 and "renamed button" in second.texts[0]
    assert rebuilt.manifest["embedded_chunks"] == 1
    assert rebuilt.manifest["reused_chunks"] == 2
    rebuilt.save(path)
    assert index_status(path, notes, "embed-a")["fresh"] is True
    assert index_status(path, notes, "embed-b")["reasons"] == ["model-changed"]

    third = CountingClient()
    changed_model = EmbeddingLibrary.build(notes, third, "embed-b", batch_size=2, existing=path)
    assert len(third.texts) == 3
    assert changed_model.model == "embed-b"
    assert changed_model.manifest["reused_chunks"] == 0


def test_embedding_resumes_from_partial_checkpoint(tmp_path):
    notes = _notes(tmp_path / "notes")
    partial = tmp_path / "embed.partial.npz"
    interrupted = CountingClient(fail_after=1)
    with pytest.raises(RuntimeError, match="interruption"):
        EmbeddingLibrary.build(notes, interrupted, "embed-a", batch_size=1, checkpoint=partial)
    assert partial.is_file()
    progress = json.loads(manifest_path(partial).read_text(encoding="utf-8"))
    assert progress["completed"] == 1 and progress["total"] == 3
    resumed = CountingClient()
    index = EmbeddingLibrary.build(notes, resumed, "embed-a", batch_size=2, checkpoint=partial)
    assert len(resumed.texts) == 2
    assert index.manifest["embedded_chunks"] == 2
    assert index.manifest["reused_chunks"] == 1
    assert index.manifest["resumed"] is True


def test_embedding_dimension_check_rejects_changed_vectors(tmp_path):
    notes = _notes(tmp_path / "notes")
    client = CountingClient(dimensions=lambda call: 2 if call == 1 else 3)
    with pytest.raises(ValueError, match="dimension mismatch"):
        EmbeddingLibrary.build(notes, client, "embed-a", batch_size=1)
    notes2 = tmp_path / "notes2"
    notes2.mkdir()
    note = notes2 / "a.md"
    note.write_text("# One\nfirst body\n# Two\nsecond body\n", encoding="utf-8")
    client2 = CountingClient()
    index = EmbeddingLibrary.build(notes2, client2, "embed-a")
    path = tmp_path / "two.npz"
    index.save(path)
    note.write_text("# One\nfirst body changed\n# Two\nsecond body\n", encoding="utf-8")
    bad = CountingClient(dimensions=lambda call: 3)
    with pytest.raises(ValueError, match="dimension mismatch"):
        EmbeddingLibrary.build(notes2, bad, "embed-a", batch_size=2, existing=path)


def test_index_and_search_cli_with_check_and_embedding_env(tmp_path, monkeypatch, capsys):
    notes = _notes(tmp_path / "notes")
    lexical = tmp_path / "lexical.npz"
    assert main(["index", str(notes), "--output", str(lexical)]) == 0
    assert lexical.is_file() and manifest_path(lexical).is_file()
    capsys.readouterr()
    assert main(["index", str(notes), "--output", str(lexical), "--check"]) == 0
    assert json.loads(capsys.readouterr().out)["fresh"] is True
    assert main(["search", "discount total", "--db", str(lexical)]) == 0
    hits = json.loads(capsys.readouterr().out)
    assert hits and hits[0]["file"] == "guide.md" and hits[0]["source"] == "lexical"
    guide = notes / "guide.md"
    guide.write_text(guide.read_text(encoding="utf-8") + "\nChanged line.\n", encoding="utf-8")
    assert main(["index", str(notes), "--output", str(lexical), "--check"]) == 1
    assert "corpus-changed" in capsys.readouterr().out

    requests = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            requests.append(body["input"])
            data = [
                {
                    "index": index,
                    "embedding": [1.0, 0.0] if "clean" in text.lower() else [0.0, 1.0],
                }
                for index, text in enumerate(body["input"])
            ]
            encoded = json.dumps({"data": data}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(encoded)))
            self.end_headers()
            self.wfile.write(encoded)

        def log_message(self, *_):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    worker = Thread(target=server.serve_forever, args=(0.02,), daemon=True)
    worker.start()
    try:
        origin = f"http://127.0.0.1:{server.server_port}/v1"
        monkeypatch.setenv("AE_EMBEDDING_URL", origin)
        monkeypatch.setenv("AE_EMBEDDING_MODEL", "embed-demo")
        monkeypatch.delenv("AE_EMBEDDING_API_KEY", raising=False)
        monkeypatch.delenv("AE_API_KEY", raising=False)
        embedding = tmp_path / "embedding.npz"
        assert (
            main(
                [
                    "index",
                    str(notes),
                    "--output",
                    str(embedding),
                    "--embedding",
                    "--batch-size",
                    "2",
                ]
            )
            == 0
        )
        first_calls = len(requests)
        assert first_calls == 2
        manifest = json.loads(manifest_path(embedding).read_text(encoding="utf-8"))
        assert manifest["kind"] == "openai-compatible-embedding"
        assert manifest["model"] == "embed-demo" and manifest["dimension"] == 2
        assert not embedding.with_name(embedding.name + ".partial.npz").exists()
        assert (
            main(
                [
                    "index",
                    str(notes),
                    "--output",
                    str(embedding),
                    "--embedding",
                    "--batch-size",
                    "2",
                ]
            )
            == 0
        )
        assert len(requests) == first_calls
        assert "reused 3" in capsys.readouterr().out
        capsys.readouterr()
        assert (
            main(
                [
                    "index",
                    str(notes),
                    "--output",
                    str(embedding),
                    "--check",
                    "--embedding-model",
                    "embed-demo",
                ]
            )
            == 0
        )
        capsys.readouterr()
        assert (
            main(
                [
                    "index",
                    str(notes),
                    "--output",
                    str(embedding),
                    "--check",
                    "--embedding-model",
                    "other-model",
                ]
            )
            == 1
        )
        assert "model-changed" in capsys.readouterr().out
        assert main(["search", "cleanup basket", "--db", str(embedding)]) == 0
        rows = json.loads(capsys.readouterr().out)
        assert rows and all(row["source"] == "embedding" for row in rows)
        assert rows[0]["file"] == "guide.md"
    finally:
        server.shutdown()
        worker.join()
