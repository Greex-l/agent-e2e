"""Offline bilingual retrieval. BM25 and latent semantic vectors share one snapshot."""

import hashlib
import json
import re
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path
from tempfile import NamedTemporaryFile

import numpy as np

NOTES = Path(__file__).with_name("knowledge")
DEFAULT_INDEX = Path(".agent-e2e/knowledge.npz")
STOP = set("the and for use a to or from on is one with if are of as at in an this by".split())
MANIFEST_SCHEMA = 1


def terms(value: str) -> list[str]:
    words = []
    for token in re.findall(r"[a-z0-9]+|[\u3400-\u9fff]+", value.lower()):
        if token[0].isascii():
            if token not in STOP:
                words.append(token)
        else:
            words.extend(token[n : n + 2] for n in range(max(1, len(token) - 1)))
    return words


def chunks(root: Path):
    """Keep source line ranges, section names and content fingerprints for citation."""
    if not root.is_dir():
        raise ValueError("Knowledge directory is missing")
    for path in sorted(root.rglob("*.md")):
        relative = path.relative_to(root)
        if any(p.startswith(".") for p in relative.parts) or not path.resolve().is_relative_to(
            root.resolve()
        ):
            continue
        heading = path.stem
        block = []
        start = 1
        lines = path.read_text(encoding="utf-8-sig").splitlines()
        for number, line in enumerate([*lines, "# end"], 1):
            title = re.match(r"^#{1,6}\s+(.+)", line)
            if title or sum(map(len, block)) + len(line) > 1100:
                content = "\n".join(block).strip()
                if content:
                    yield {
                        "file": relative.as_posix(),
                        "line": start,
                        "end": number - 1,
                        "section": heading,
                        "text": content,
                        "fingerprint": hashlib.sha256(content.encode()).hexdigest()[:12],
                    }
                block = []
                start = number
            if title:
                heading = title.group(1)
                start = number + 1
            else:
                block.append(line)


def fingerprint_docs(docs) -> str:
    """Stable corpus fingerprint from relative paths, line ranges and chunk fingerprints."""
    rows = [[doc["file"], doc["line"], doc["end"], doc.get("fingerprint", "")] for doc in docs]
    encoded = json.dumps(rows, ensure_ascii=False, separators=(",", ":")).encode()
    return hashlib.sha256(encoded).hexdigest()[:16]


def model_fingerprint(model: str) -> str:
    return hashlib.sha256(str(model).encode()).hexdigest()[:16]


def manifest_path(path: Path) -> Path:
    path = Path(path)
    return path.with_name(path.name + ".manifest.json")


def write_sidecar_manifest(path: Path, manifest: dict):
    if not manifest:
        return
    target = manifest_path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile("w", dir=target.parent, delete=False, encoding="utf-8") as handle:
        json.dump(manifest, handle, ensure_ascii=False, indent=2)
        handle.write("\n")
    Path(handle.name).replace(target)


def _manifest_from_saved(saved, path: Path) -> dict:
    if "manifest" in saved:
        try:
            value = json.loads(str(saved["manifest"]))
        except json.JSONDecodeError:
            value = None
        if isinstance(value, dict):
            return value
    sidecar = manifest_path(path)
    if sidecar.is_file():
        try:
            value = json.loads(sidecar.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            value = None
        if isinstance(value, dict):
            return value
    return {}


def _lexical_manifest(docs, extra=None) -> dict:
    return {
        "schema": MANIFEST_SCHEMA,
        "kind": "lexical",
        "chunks": len(docs),
        "corpus_fingerprint": fingerprint_docs(docs),
        "created": datetime.now(UTC).isoformat(timespec="seconds"),
        **(extra or {}),
    }


class Library:
    def __init__(self, docs, words, counts, basis, manifest=None):
        self.docs, self.words, self.counts, self.basis = docs, words, counts, basis
        self.manifest = dict(manifest or {})
        self.lookup = {word: n for n, word in enumerate(words)}
        self.lengths = counts.sum(axis=1)
        self.idf = np.log((len(docs) + 1) / (1 + (counts > 0).sum(axis=0))) + 1
        vectors = (np.log1p(counts) * self.idf) @ basis
        self.vectors = vectors / np.maximum(1e-10, np.linalg.norm(vectors, axis=1, keepdims=True))

    @classmethod
    def from_docs(cls, docs):
        docs = list(docs)
        if len(docs) > 2048:
            raise ValueError("Split this corpus into indexes of at most 2048 sections")
        rows = [
            Counter(terms(doc["section"] + " " + doc["section"] + " " + doc["text"]))
            for doc in docs
        ]
        freq = Counter(term for row in rows for term in row)
        if not freq:
            raise ValueError("No searchable Markdown in this directory")
        words = [w for w, _ in freq.most_common(8192)]
        mapping = {w: i for i, w in enumerate(words)}
        counts = np.zeros((len(rows), len(words)), dtype=np.float32)
        for idx, row in enumerate(rows):
            for token, n in row.items():
                if token in mapping:
                    counts[idx, mapping[token]] = n
        weights = np.log1p(counts) * (np.log((len(rows) + 1) / (1 + (counts > 0).sum(axis=0))) + 1)
        rank = min(64, max(1, round(len(rows) * 0.7)), len(words))
        if min(weights.shape) > 96:
            # Deterministic randomized range finder bounds the cost for larger notebooks.
            sketch = weights @ np.random.default_rng(13).standard_normal((len(words), rank + 8))
            q, _ = np.linalg.qr(sketch)
            weights = q.T @ weights
        _, _, vt = np.linalg.svd(weights, full_matrices=False)
        return cls(docs, words, counts, vt[:rank].T, _lexical_manifest(docs))

    @classmethod
    def build(cls, root: Path = NOTES):
        return cls.from_docs(list(chunks(root)))

    def save(self, path: Path):
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        manifest = _lexical_manifest(
            self.docs,
            {"created": self.manifest.get("created") or _stamp()},
        )
        self.manifest = manifest
        with NamedTemporaryFile(dir=path.parent, delete=False) as f:
            np.savez_compressed(
                f,
                kind="lexical",
                docs=json.dumps(self.docs, ensure_ascii=False),
                words=self.words,
                counts=self.counts,
                basis=self.basis,
                manifest=json.dumps(manifest, ensure_ascii=False),
            )
        Path(f.name).replace(path)
        write_sidecar_manifest(path, manifest)

    @classmethod
    def read(cls, path: Path):
        with np.load(path, allow_pickle=False) as saved:
            docs = json.loads(str(saved["docs"]))
            manifest = _manifest_from_saved(saved, Path(path))
            return cls(docs, saved["words"].tolist(), saved["counts"], saved["basis"], manifest)

    def search(self, query: str, limit: int = 3):
        tokens = Counter(terms(query))
        ids = [self.lookup[t] for t in tokens if t in self.lookup]
        if not ids:
            return []
        freq = self.counts[:, ids]
        hits = (freq > 0).sum(axis=0)
        idf = np.log(1 + (len(self.docs) - hits + 0.5) / (hits + 0.5))
        norm = 1.2 * (0.25 + 0.75 * self.lengths / max(self.lengths.mean(), 1.0))
        bm25 = (idf * (freq * 2.2) / (freq + norm[:, None])).sum(axis=1)
        q = np.array([tokens[self.words[i]] for i in ids])
        vector = (np.log1p(q) * self.idf[ids]) @ self.basis[ids]
        cosine = self.vectors @ (vector / max(np.linalg.norm(vector), 1e-10))
        fused = Counter()
        for scores, threshold in [(bm25, 0), (cosine, 0.12)]:
            for rank, i in enumerate(np.argsort(-scores, kind="stable")[:20], 1):
                if scores[i] > threshold:
                    fused[int(i)] += 1 / (20 + rank)
        return [
            {
                **self.docs[i],
                "bm25": round(float(bm25[i]), 3),
                "cosine": round(float(cosine[i]), 3),
                "rrf": round(score, 6),
            }
            for i, score in fused.most_common(limit)
        ]


def _stamp() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def index_status(path: Path, root: Path | None = None, model: str | None = None) -> dict:
    """Report whether an index still matches its recorded corpus and embedding model."""
    path = Path(path)
    if not path.is_file():
        return {"fresh": False, "reasons": ["missing"], "kind": "", "manifest": {}}
    try:
        with np.load(path, allow_pickle=False) as saved:
            kind = str(saved["kind"]) if "kind" in saved else "lexical"
            manifest = _manifest_from_saved(saved, path)
            docs = json.loads(str(saved["docs"])) if "docs" in saved else []
    except (OSError, ValueError, KeyError, json.JSONDecodeError) as exc:
        return {
            "fresh": False,
            "reasons": ["unreadable"],
            "kind": "",
            "manifest": {},
            "error": type(exc).__name__,
        }
    reasons = []
    if not manifest:
        reasons.append("manifest-missing")
    elif manifest.get("corpus_fingerprint") != fingerprint_docs(docs):
        reasons.append("manifest-corpus-mismatch")
    current = None
    if root is not None:
        try:
            current = fingerprint_docs(list(chunks(Path(root))))
        except (OSError, ValueError):
            reasons.append("corpus-unreadable")
        else:
            if manifest.get("corpus_fingerprint") != current:
                reasons.append("corpus-changed")
    if model is not None:
        if kind != "openai-compatible-embedding":
            reasons.append("not-an-embedding-index")
        elif manifest.get("model_fingerprint") != model_fingerprint(model):
            reasons.append("model-changed")
    return {
        "fresh": not reasons,
        "reasons": reasons,
        "kind": kind,
        "chunks": len(docs),
        "corpus_fingerprint": current or fingerprint_docs(docs),
        "manifest": manifest,
    }


def library(path: Path | None):
    if not path:
        return Library.build()
    try:
        with np.load(path, allow_pickle=False) as saved:
            kind = str(saved["kind"]) if "kind" in saved else ""
    except (OSError, ValueError) as exc:
        raise ValueError("Knowledge index is unreadable") from exc
    if kind == "openai-compatible-embedding":
        from .providers import OpenAICompatible
        from .remote_index import EmbeddingLibrary

        client, _ = OpenAICompatible.from_env("embedding")
        return _RemoteSearch(EmbeddingLibrary.read(path), client)
    return Library.read(path)


class _RemoteSearch:
    def __init__(self, index, client):
        self.index, self.client = index, client
        self.docs = index.docs

    def search(self, query, limit=3):
        return self.index.search(query, limit, self.client)
