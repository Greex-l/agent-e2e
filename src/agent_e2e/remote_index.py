"""Optional OpenAI-compatible embedding index layered on the local lexical index."""

import json
from datetime import UTC, datetime
from pathlib import Path
from tempfile import NamedTemporaryFile

import numpy as np

from .retrieval import (
    MANIFEST_SCHEMA,
    Library,
    _manifest_from_saved,
    chunks,
    fingerprint_docs,
    model_fingerprint,
    write_sidecar_manifest,
)

MAX_DIMENSION = 32768


def _doc_reference(doc: dict) -> str:
    """Return a stable reference for one chunk, including its line range."""
    return f"{doc['file']}#L{doc['line']}-L{doc['end']}"


def _stamp() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def _validate_matrix(matrix, rows: int, *, label: str) -> np.ndarray:
    array = np.asarray(matrix, dtype=np.float32)
    if array.ndim != 2 or array.shape[0] != rows:
        raise ValueError(f"{label} rows do not match the knowledge documents")
    if array.shape[1] == 0 or array.shape[1] > MAX_DIMENSION:
        raise ValueError(f"{label} dimension is outside the supported range")
    if not np.isfinite(array).all():
        raise ValueError(f"{label} contain a non-finite value")
    return array


class EmbeddingLibrary:
    def __init__(self, lexical: Library, embeddings: np.ndarray, model: str, manifest=None):
        if not isinstance(model, str) or not model.strip():
            raise ValueError("Embedding model name must be non-empty")
        matrix = _validate_matrix(embeddings, len(lexical.docs), label="Embedding")
        self.lexical = lexical
        self.docs = lexical.docs
        self.embeddings = matrix / np.maximum(1e-10, np.linalg.norm(matrix, axis=1, keepdims=True))
        self.model = model
        self.dimension = int(matrix.shape[1])
        self.manifest = dict(manifest or {})

    @classmethod
    def build(
        cls,
        root,
        client,
        model: str,
        batch_size: int = 32,
        *,
        existing: Path | None = None,
        checkpoint: Path | None = None,
    ):
        """Embed missing chunks in batches, reusing unchanged vectors and checkpoints."""
        if type(batch_size) is not int or not 1 <= batch_size <= 256:
            raise ValueError("Embedding batch size must be between 1 and 256")
        if not isinstance(model, str) or not model.strip():
            raise ValueError("Embedding model name must be non-empty")
        docs = list(chunks(root))
        lexical = Library.build(root)
        if [doc["fingerprint"] for doc in docs] != [doc["fingerprint"] for doc in lexical.docs]:
            raise ValueError("Lexical and embedding document order changed")
        model_fp = model_fingerprint(model)
        corpus_fp = fingerprint_docs(docs)
        cache: dict[str, np.ndarray] = {}

        def absorb(fingerprints, vectors, expected_rows, label):
            matrix = _validate_matrix(vectors, expected_rows, label=label)
            if len(fingerprints) != expected_rows:
                raise ValueError(f"{label} fingerprints do not match rows")
            if cache:
                known = len(next(iter(cache.values())))
                if matrix.shape[1] != known:
                    raise ValueError(
                        f"Embedding dimension mismatch: expected {known}, got {matrix.shape[1]}"
                    )
            for fingerprint, row in zip(fingerprints, matrix, strict=True):
                cache.setdefault(str(fingerprint), row.copy())

        if existing and Path(existing).is_file():
            try:
                loaded = cls.read(Path(existing))
            except (OSError, ValueError, KeyError, json.JSONDecodeError):
                loaded = None
            if loaded is not None:
                recorded = loaded.manifest.get("model_fingerprint") or model_fingerprint(
                    loaded.model
                )
                if recorded == model_fp:
                    absorb(
                        [doc.get("fingerprint", "") for doc in loaded.docs],
                        loaded.embeddings,
                        len(loaded.docs),
                        "Existing embedding",
                    )

        partial = Path(checkpoint) if checkpoint else None
        resumed = False
        if partial and partial.is_file():
            try:
                with np.load(partial, allow_pickle=False) as saved:
                    recorded = (
                        str(saved["model_fingerprint"]) if "model_fingerprint" in saved else ""
                    )
                    if recorded == model_fp:
                        fingerprints = json.loads(str(saved["fingerprints"]))
                        vectors = np.asarray(saved["embeddings"], dtype=np.float32)
                        absorb(
                            fingerprints,
                            vectors,
                            len(fingerprints),
                            "Checkpoint embedding",
                        )
                        resumed = True
            except (OSError, ValueError, KeyError, json.JSONDecodeError):
                resumed = False

        def write_checkpoint():
            if not partial:
                return
            partial.parent.mkdir(parents=True, exist_ok=True)
            fingerprints = list(cache)
            matrix = np.stack([cache[key] for key in fingerprints]).astype(np.float32)
            with NamedTemporaryFile(dir=partial.parent, delete=False) as handle:
                np.savez_compressed(
                    handle,
                    model=model,
                    model_fingerprint=model_fp,
                    corpus_fingerprint=corpus_fp,
                    fingerprints=json.dumps(fingerprints, ensure_ascii=False),
                    embeddings=matrix,
                )
            Path(handle.name).replace(partial)
            write_sidecar_manifest(
                partial,
                {
                    "schema": MANIFEST_SCHEMA,
                    "kind": "embedding-checkpoint",
                    "model": model,
                    "model_fingerprint": model_fp,
                    "corpus_fingerprint": corpus_fp,
                    "completed": len(cache),
                    "total": len(docs),
                },
            )

        missing = [doc for doc in docs if doc["fingerprint"] not in cache]
        dimension = len(next(iter(cache.values()))) if cache else None
        batches = 0
        for offset in range(0, len(missing), batch_size):
            batch = missing[offset : offset + batch_size]
            texts = [doc["section"] + "\n" + doc["text"] for doc in batch]
            vectors = client.embeddings(texts, model)
            if not isinstance(vectors, list) or len(vectors) != len(batch):
                raise RuntimeError("Provider returned the wrong number of embeddings")
            try:
                matrix = np.asarray(vectors, dtype=np.float32)
            except (TypeError, ValueError) as exc:
                raise RuntimeError("Provider returned invalid embeddings") from exc
            if matrix.ndim != 2 or matrix.shape[0] != len(batch):
                raise RuntimeError("Provider returned invalid embeddings")
            if dimension is None:
                if matrix.shape[1] == 0 or matrix.shape[1] > MAX_DIMENSION:
                    raise RuntimeError("Provider returned an invalid embedding dimension")
                dimension = int(matrix.shape[1])
            elif matrix.shape[1] != dimension:
                raise ValueError(
                    f"Embedding dimension mismatch: expected {dimension}, got {matrix.shape[1]}"
                )
            if not np.isfinite(matrix).all():
                raise RuntimeError("Provider returned a non-finite embedding")
            for doc, row in zip(batch, matrix, strict=True):
                cache[doc["fingerprint"]] = row.copy()
            batches += 1
            write_checkpoint()

        matrix = np.asarray([cache[doc["fingerprint"]] for doc in docs], dtype=np.float32)
        manifest = {
            "schema": MANIFEST_SCHEMA,
            "kind": "openai-compatible-embedding",
            "model": model,
            "model_fingerprint": model_fp,
            "dimension": int(matrix.shape[1]),
            "chunks": len(docs),
            "corpus_fingerprint": corpus_fp,
            "created": _stamp(),
            "embedded_chunks": len(missing),
            "reused_chunks": len(docs) - len(missing),
            "batches": batches,
            "resumed": resumed,
        }
        return cls(lexical, matrix, model, manifest)

    def save(self, path):
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        manifest = {
            **self.manifest,
            "schema": MANIFEST_SCHEMA,
            "kind": "openai-compatible-embedding",
            "model": self.model,
            "model_fingerprint": model_fingerprint(self.model),
            "dimension": self.dimension,
            "chunks": len(self.docs),
            "corpus_fingerprint": fingerprint_docs(self.docs),
            "created": self.manifest.get("created") or _stamp(),
        }
        self.manifest = manifest
        with NamedTemporaryFile(dir=path.parent, delete=False) as output:
            np.savez_compressed(
                output,
                kind="openai-compatible-embedding",
                model=self.model,
                docs=json.dumps(self.docs, ensure_ascii=False),
                words=self.lexical.words,
                counts=self.lexical.counts,
                basis=self.lexical.basis,
                embeddings=self.embeddings,
                manifest=json.dumps(manifest, ensure_ascii=False),
            )
        Path(output.name).replace(path)
        write_sidecar_manifest(path, manifest)

    @classmethod
    def read(cls, path):
        with np.load(path, allow_pickle=False) as saved:
            manifest = _manifest_from_saved(saved, Path(path))
            lexical = Library(
                json.loads(str(saved["docs"])),
                saved["words"].tolist(),
                saved["counts"],
                saved["basis"],
            )
            embeddings = saved["embeddings"]
            model = str(saved["model"])
            library = cls(lexical, embeddings, model, manifest)
            if manifest:
                if manifest.get("dimension") not in (None, library.dimension):
                    raise ValueError("Embedding index manifest dimension does not match")
                if manifest.get("chunks") not in (None, len(library.docs)):
                    raise ValueError("Embedding index manifest chunk count does not match")
                if manifest.get("kind") not in (None, "openai-compatible-embedding"):
                    raise ValueError("Embedding index manifest kind does not match")
                recorded = manifest.get("model_fingerprint")
                if recorded is not None and recorded != model_fingerprint(model):
                    raise ValueError("Embedding index manifest model fingerprint does not match")
            return library

    def search(self, query: str, limit: int = 3, client=None):
        if client is None:
            raise ValueError("An embedding client is required for semantic search")
        query_vector = np.asarray(client.embeddings([query], self.model)[0], dtype=np.float32)
        if query_vector.ndim != 1 or query_vector.shape[0] != self.dimension:
            raise RuntimeError(
                f"Query embedding dimension mismatch: expected {self.dimension}, "
                f"got {query_vector.shape[0] if query_vector.ndim == 1 else 'invalid'}"
            )
        if not np.isfinite(query_vector).all():
            raise RuntimeError("Provider returned a non-finite embedding")
        query_vector /= max(1e-10, float(np.linalg.norm(query_vector)))
        cosine = self.embeddings @ query_vector
        lexical = self.lexical.search(query, limit=20)
        # A Markdown file can produce many chunks. Mapping by file silently
        # discarded all but the last chunk, so lexical RRF scores were attached
        # to the wrong embedding row. File plus line range identifies a chunk.
        by_reference = {_doc_reference(doc): i for i, doc in enumerate(self.docs)}
        ranks = {}
        for rank, doc in enumerate(lexical, 1):
            index = by_reference.get(_doc_reference(doc))
            if index is not None:
                ranks[index] = ranks.get(index, 0) + 1 / (20 + rank)
        for rank, index in enumerate(np.argsort(-cosine, kind="stable")[:20], 1):
            if cosine[index] > 0.12:
                ranks[int(index)] = ranks.get(int(index), 0) + 1 / (20 + rank)
        return [
            {
                **self.docs[index],
                "cosine": round(float(cosine[index]), 6),
                "rrf": round(score, 6),
            }
            for index, score in sorted(ranks.items(), key=lambda item: -item[1])[:limit]
        ]


def remote_library(path, client):
    with np.load(path, allow_pickle=False) as saved:
        kind = str(saved["kind"]) if "kind" in saved else ""
    return (
        EmbeddingLibrary.read(path) if kind == "openai-compatible-embedding" else Library.read(path)
    )
