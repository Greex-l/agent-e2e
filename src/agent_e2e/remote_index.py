"""Optional OpenAI-compatible embedding index layered on the local lexical index."""

import json
from pathlib import Path
from tempfile import NamedTemporaryFile

import numpy as np

from .retrieval import Library, chunks


def _doc_reference(doc: dict) -> str:
    """Return a stable reference for one chunk, including its line range."""
    return f"{doc['file']}#L{doc['line']}-L{doc['end']}"


class EmbeddingLibrary:
    def __init__(self, lexical: Library, embeddings: np.ndarray, model: str):
        if embeddings.ndim != 2 or embeddings.shape[0] != len(lexical.docs):
            raise ValueError("Embedding rows do not match the knowledge documents")
        self.lexical = lexical
        self.docs = lexical.docs
        self.embeddings = embeddings / np.maximum(
            1e-10, np.linalg.norm(embeddings, axis=1, keepdims=True)
        )
        self.model = model

    @classmethod
    def build(cls, root, client, model: str, batch_size: int = 32):
        docs = list(chunks(root))
        lexical = Library.build(root)
        if [doc["fingerprint"] for doc in docs] != [doc["fingerprint"] for doc in lexical.docs]:
            raise ValueError("Lexical and embedding document order changed")
        vectors = []
        for offset in range(0, len(docs), batch_size):
            texts = [
                doc["section"] + "\n" + doc["text"] for doc in docs[offset : offset + batch_size]
            ]
            vectors.extend(client.embeddings(texts, model))
        return cls(lexical, np.asarray(vectors, dtype=np.float32), model)

    def save(self, path):
        path.parent.mkdir(parents=True, exist_ok=True)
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
            )
        Path(output.name).replace(path)

    @classmethod
    def read(cls, path):
        with np.load(path, allow_pickle=False) as saved:
            lexical = Library(
                json.loads(str(saved["docs"])),
                saved["words"].tolist(),
                saved["counts"],
                saved["basis"],
            )
            return cls(lexical, saved["embeddings"], str(saved["model"]))

    def search(self, query: str, limit: int = 3, client=None):
        if client is None:
            raise ValueError("An embedding client is required for semantic search")
        query_vector = np.asarray(client.embeddings([query], self.model)[0], dtype=np.float32)
        query_vector /= max(1e-10, np.linalg.norm(query_vector))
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
