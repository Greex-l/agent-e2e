"""Unified retrieval provider with lexical, embedding, live and rerank provenance."""

import hashlib
import json
from collections import Counter
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Protocol

import numpy as np

from .hybrid import LAGGING_PAGES, LiveSearch
from .hybrid import NOTES as HYBRID_NOTES
from .hybrid import chunks as hybrid_chunks
from .providers import OpenAICompatible
from .remote_index import EmbeddingLibrary
from .retrieval import NOTES, Library, chunks, terms

SENSITIVE_KEYS = {
    "url",
    "uri",
    "api_key",
    "apikey",
    "authorization",
    "headers",
    "request_headers",
    "token",
    "password",
    "secret",
}
STANDARD_FIELDS = {
    "file",
    "line",
    "end",
    "text",
    "section",
    "source",
    "score",
    "retrieval_route",
    "fingerprint",
    "metadata",
}
RRF_K = 60


class KnowledgeUnavailable(RuntimeError):
    """A provider route is explicitly enabled but unavailable or blocked."""


def clean_metadata(value):
    if isinstance(value, dict):
        return {
            str(key): clean_metadata(item)
            for key, item in value.items()
            if str(key).lower() not in SENSITIVE_KEYS
        }
    if isinstance(value, list):
        return [clean_metadata(item) for item in value]
    if isinstance(value, tuple):
        return [clean_metadata(item) for item in value]
    return value


def _stamp_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:12]


@dataclass(frozen=True)
class SearchHit:
    file: str
    line: int
    end: int
    text: str
    section: str = ""
    source: str = "lexical"
    score: float | None = None
    retrieval_route: str = "lexical"
    fingerprint: str = ""
    metadata: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self):
        object.__setattr__(self, "metadata", clean_metadata(dict(self.metadata or {})))
        if not self.fingerprint:
            object.__setattr__(self, "fingerprint", _stamp_text(self.text))
        if not self.end or self.end < self.line:
            object.__setattr__(self, "end", self.line)

    def __getitem__(self, key):
        if key in self.__dataclass_fields__:
            return getattr(self, key)
        if key in self.metadata:
            return self.metadata[key]
        raise KeyError(key)

    def get(self, key, default=None):
        try:
            return self[key]
        except KeyError:
            return default

    @property
    def reference(self) -> str:
        return f"{self.file}#L{self.line}"

    def to_dict(self, *, text_limit: int | None = None) -> dict[str, Any]:
        text = self.text
        if text_limit is not None and len(text) > text_limit:
            text = text[:text_limit]
        metadata = clean_metadata(self.metadata)
        data: dict[str, Any] = {
            "file": self.file,
            "line": self.line,
            "end": self.end,
            "section": self.section,
            "text": text,
            "fingerprint": self.fingerprint,
            "source": self.source,
            "score": self.score,
            "retrieval_route": self.retrieval_route,
        }
        for key, value in metadata.items():
            data.setdefault(key, value)
        data["metadata"] = metadata
        return data


class KnowledgeProvider(Protocol):
    def search(self, query: str, limit: int = 5) -> list[SearchHit]:
        """Return cited hits with stable file, line range and route provenance."""


class Reranker(Protocol):
    name: str
    model: str

    def score(self, query: str, hits: list[SearchHit]) -> list[tuple[int, float]]:
        """Return (candidate index, score) pairs for the supplied hits."""


class LivePageProvider(Protocol):
    def cql_search(self, query: str, limit: int = 10):
        """Return page records, reachability and a bounded diagnostic note."""


def normalize_hit(item) -> SearchHit:
    """Accept SearchHit or legacy dict-shaped search results without losing citations."""
    if isinstance(item, SearchHit):
        return item
    if not isinstance(item, dict):
        item = dict(item)
    file = item.get("file")
    line = item.get("line")
    text = item.get("text")
    if not isinstance(file, str) or not file or type(line) is not int or not isinstance(text, str):
        raise ValueError("Knowledge hits need file, integer line and text")
    end = item.get("end")
    if type(end) is not int:
        end = line
    source = item.get("source") or item.get("retrieval_route") or "lexical"
    if source == "rrf":
        source = "lexical"
    route = item.get("retrieval_route") or str(source)
    score = item.get("score", item.get("rrf"))
    if isinstance(score, bool) or not isinstance(score, (int, float)):
        score = None
    else:
        score = round(float(score), 6)
    metadata = {
        key: value for key, value in item.items() if key not in STANDARD_FIELDS and key != "url"
    }
    if "metadata" in item and isinstance(item["metadata"], dict):
        metadata.update(item["metadata"])
    metadata.setdefault("routes", [str(source)])
    return SearchHit(
        file=file,
        line=line,
        end=end,
        text=text,
        section=str(item.get("section") or item.get("title") or ""),
        source=str(source),
        score=score,
        retrieval_route=str(route),
        fingerprint=str(item.get("fingerprint") or ""),
        metadata=metadata,
    )


def summarize_hit(hit: SearchHit) -> dict[str, Any]:
    data: dict[str, Any] = {
        "file": hit.file,
        "line": hit.line,
        "end": hit.end,
        "source": hit.source,
        "score": hit.score,
        "retrieval_route": hit.retrieval_route,
        "fingerprint": hit.fingerprint,
    }
    if hit.section:
        data["section"] = hit.section
    for key in ("page_id", "title", "updated", "page_level", "reranked", "fallback"):
        if key in hit.metadata:
            data[key] = clean_metadata(hit.metadata[key])
    return data


def _report(
    *,
    mode: str,
    routes: list[str],
    rerank: bool,
    rerank_applied: bool,
    model: str,
    rerank_model: str,
    status: str,
    fallback: dict | None,
    note: str,
    hits: list[SearchHit],
) -> dict[str, Any]:
    return {
        "mode": mode,
        "routes": list(dict.fromkeys(routes)),
        "rerank": bool(rerank),
        "rerank_applied": bool(rerank_applied),
        "model": model,
        "rerank_model": rerank_model,
        "status": status,
        "fallback": clean_metadata(fallback) if fallback else None,
        "note": note,
        "hits": [summarize_hit(hit) for hit in hits],
    }


def _safe_reason(exc: Exception) -> str:
    message = str(exc)
    if isinstance(exc, ValueError) and (
        message.startswith("Set AE_")
        or message.startswith("Knowledge")
        or message.startswith("Embedding")
        or message.startswith("Provider URL")
    ):
        return message[:160]
    return type(exc).__name__


class EmptyBase:
    retrieval_route = "lexical"
    model = ""

    def search(self, query: str, limit: int = 5) -> list[SearchHit]:
        return []


class LexicalBase:
    retrieval_route = "lexical"
    model = ""

    def __init__(self, index: Library):
        self.index = index

    def search(self, query: str, limit: int = 5) -> list[SearchHit]:
        hits = []
        for row in self.index.search(query, limit):
            metadata = {key: row[key] for key in ("bm25", "cosine", "rrf") if key in row}
            metadata.update(
                {
                    key: value
                    for key, value in row.items()
                    if key not in STANDARD_FIELDS and key not in metadata and key != "url"
                }
            )
            metadata["routes"] = ["lexical"]
            hits.append(
                SearchHit(
                    file=row["file"],
                    line=row["line"],
                    end=row["end"],
                    text=row["text"],
                    section=row.get("section", ""),
                    source="lexical",
                    score=row.get("rrf", row.get("cosine")),
                    retrieval_route="lexical",
                    fingerprint=row.get("fingerprint", ""),
                    metadata=metadata,
                )
            )
        return hits


class EmbeddingBase:
    retrieval_route = "lexical+embedding"

    def __init__(self, index: EmbeddingLibrary, client: OpenAICompatible | None = None):
        self.index = index
        self.client = client
        self.model = index.model

    def search(self, query: str, limit: int = 5) -> list[SearchHit]:
        client = self.client
        if client is None:
            client, _ = OpenAICompatible.from_env("embedding")
        hits = []
        for row in self.index.search(query, limit, client):
            metadata = {key: row[key] for key in ("cosine", "rrf") if key in row}
            metadata.update(
                {
                    key: value
                    for key, value in row.items()
                    if key not in STANDARD_FIELDS and key not in metadata and key != "url"
                }
            )
            metadata["routes"] = ["lexical", "embedding"]
            metadata["model"] = self.index.model
            hits.append(
                SearchHit(
                    file=row["file"],
                    line=row["line"],
                    end=row["end"],
                    text=row["text"],
                    section=row.get("section", ""),
                    source="embedding",
                    score=row.get("rrf", row.get("cosine")),
                    retrieval_route="lexical+embedding",
                    fingerprint=row.get("fingerprint", ""),
                    metadata=metadata,
                )
            )
        return hits


class JsonKnowledge:
    retrieval_route = "lexical"
    model = ""

    def __init__(self, path: Path, *, exclude_page_ids=()):
        self.path = Path(path)
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise ValueError("Knowledge JSON is unreadable") from exc
        items = raw
        if isinstance(raw, dict):
            items = raw.get("notes", raw.get("hits", raw))
        if isinstance(items, dict):
            items = [items]
        if not isinstance(items, list) or not all(isinstance(item, dict) for item in items):
            raise ValueError("Knowledge JSON must contain a list of note objects")
        excluded = {str(value) for value in exclude_page_ids}
        self.hits = []
        for item in items:
            if str(item.get("page_id", "")) in excluded:
                continue
            self.hits.append(
                normalize_hit(
                    {
                        **item,
                        "source": item.get("source", "lexical"),
                        "retrieval_route": item.get("retrieval_route", "lexical"),
                    }
                )
            )

    def search(self, query: str, limit: int = 5) -> list[SearchHit]:
        query_terms = Counter(terms(query))
        if not query_terms:
            return []
        scored = []
        for index, hit in enumerate(self.hits):
            haystack = Counter(terms(hit.section + " " + hit.text))
            score = sum(
                min(weight, 3) * haystack.get(token, 0) for token, weight in query_terms.items()
            )
            if score > 0:
                scored.append((float(score), index, hit))
        scored.sort(key=lambda item: (-item[0], item[1]))
        return [
            replace(
                hit,
                score=round(score, 3),
                retrieval_route="lexical",
                metadata={**hit.metadata, "routes": ["lexical"]},
            )
            for score, _index, hit in scored[:limit]
        ]


def pages_from_docs(docs) -> tuple[dict[str, dict], dict[str, tuple[str, int, int, str]]]:
    docs = list(docs)
    pages: dict[str, dict] = {}
    spans: dict[str, tuple[str, int, int, str]] = {}
    for doc in docs:
        page_id = doc.get("page_id")
        if not page_id:
            continue
        page_id = str(page_id)
        page = pages.setdefault(
            page_id,
            {
                "page_id": page_id,
                "title": str(doc.get("title") or doc.get("section") or page_id),
                "updated": str(doc.get("updated") or ""),
                "space": str(doc.get("space") or ""),
                "url": "",
                "text": "",
            },
        )
        page["text"] += (
            ("\n" if page["text"] else "") + doc.get("section", "") + "\n" + doc.get("text", "")
        )
        span = spans.get(page_id)
        if span is None:
            spans[page_id] = (doc["file"], doc["line"], doc["end"], str(doc.get("fingerprint", "")))
        else:
            file, line, end, fingerprint = span
            spans[page_id] = (
                file,
                min(line, doc["line"]),
                max(end, doc["end"]),
                fingerprint,
            )
    return pages, spans


class LiveKnowledge:
    retrieval_route = "live"
    model = ""

    def __init__(
        self,
        pages: dict[str, dict],
        spans: dict[str, tuple[str, int, int, str]],
        *,
        space="STUDIO",
        reachable=True,
        searcher: LivePageProvider | None = None,
    ):
        self.pages = pages
        self.spans = spans
        self.space = space
        self.reachable = reachable
        self.live = searcher or LiveSearch(pages, reachable=reachable)

    def search(self, query: str, limit: int = 5) -> list[SearchHit]:
        if not self.reachable:
            raise KnowledgeUnavailable("Live route is unreachable")
        escaped = query.replace('"', " ").strip()
        if not escaped or not terms(escaped):
            return []
        has_space = bool(
            self.space
            and any(
                str(page.get("space", "")).upper() == self.space.upper()
                for page in self.pages.values()
            )
        )
        clause = f"type=page AND space={self.space.upper()} AND " if has_space else "type=page AND "
        found, reachable, _note = self.live.cql_search(f'{clause}text~"{escaped}"', limit)
        if not reachable:
            raise KnowledgeUnavailable("Live route is unreachable")
        hits = []
        for page in found:
            page_id = str(page.get("page_id", ""))
            span = self.spans.get(page_id)
            if span is None:
                continue
            file, line, end, fingerprint = span
            record = self.pages.get(page_id, {})
            text = str(record.get("text") or page.get("excerpt") or page.get("title") or "").strip()
            hits.append(
                SearchHit(
                    file=file,
                    line=line,
                    end=end,
                    text=text[:1200],
                    section=str(page.get("title") or ""),
                    source="live",
                    score=None,
                    retrieval_route="live",
                    fingerprint=fingerprint,
                    metadata={
                        "page_id": page_id,
                        "title": page.get("title", ""),
                        "updated": page.get("updated", ""),
                        "space": record.get("space", ""),
                        "page_level": True,
                        "routes": ["live"],
                    },
                )
            )
        return hits


def _hit_key(hit: SearchHit):
    return (hit.file, hit.line, hit.end, hit.fingerprint or hit.text[:80])


def rrf_fuse(ranked_lists: list[list[SearchHit]], k: int = RRF_K) -> list[SearchHit]:
    scores: dict[tuple, float] = {}
    merged: dict[tuple, SearchHit] = {}
    order: list[tuple] = []
    for hits in ranked_lists:
        for rank, hit in enumerate(hits, 1):
            key = _hit_key(hit)
            scores[key] = scores.get(key, 0.0) + 1.0 / (k + rank)
            if key not in merged:
                metadata = clean_metadata(dict(hit.metadata))
                routes = list(metadata.get("routes") or [hit.source])
                metadata["routes"] = routes
                merged[key] = replace(hit, metadata=metadata)
                order.append(key)
            else:
                existing = merged[key]
                routes = list(existing.metadata.get("routes") or [existing.source])
                for route in hit.metadata.get("routes") or [hit.source]:
                    if route not in routes:
                        routes.append(route)
                extra = {
                    name: value
                    for name, value in hit.metadata.items()
                    if name not in existing.metadata and name != "routes"
                }
                merged[key] = replace(
                    existing, metadata={**existing.metadata, **extra, "routes": routes}
                )
    position = {key: index for index, key in enumerate(order)}
    sorted_keys = sorted(order, key=lambda key: (-scores[key], position[key]))
    results = []
    for key in sorted_keys:
        hit = merged[key]
        routes = list(hit.metadata.get("routes") or [hit.source])
        results.append(
            replace(
                hit,
                score=round(scores[key], 6),
                retrieval_route="+".join(routes),
                metadata={**hit.metadata, "routes": routes},
            )
        )
    return results


class LocalReranker:
    name = "local"
    model = "local-lexical"

    def score(self, query: str, hits: list[SearchHit]) -> list[tuple[int, float]]:
        query_terms = Counter(terms(query))
        if not hits:
            return []
        if not query_terms:
            return [(index, 0.0) for index in range(len(hits))]
        scored = []
        for index, hit in enumerate(hits):
            heading = set(terms(hit.section))
            haystack = Counter(terms(hit.section + " " + hit.text))
            score = 0.0
            for token, weight in query_terms.items():
                count = haystack.get(token, 0)
                if count:
                    score += min(weight, 3) * count * (2.0 if token in heading else 1.0)
            scored.append((index, float(score)))
        scored.sort(key=lambda pair: (-pair[1], pair[0]))
        return scored


class RemoteReranker:
    name = "remote"

    def __init__(self, client: OpenAICompatible, model: str):
        self.client = client
        self.model = model

    @classmethod
    def from_env(cls):
        client, model = OpenAICompatible.from_env("rerank")
        return cls(client, model)

    def score(self, query: str, hits: list[SearchHit]) -> list[tuple[int, float]]:
        if not hits:
            return []
        documents = [(hit.section + "\n" + hit.text).strip()[:8000] for hit in hits]
        return self.client.rerank(query, documents, self.model)


class KnowledgeRouter:
    """Compose a base route with optional live fusion, rerank and explicit fallback."""

    def __init__(
        self,
        base,
        *,
        live=None,
        reranker: Reranker | None = None,
        mode: str = "lexical",
        allow_fallback: bool = False,
        fallback=None,
        note: str = "",
        model: str = "",
    ):
        self.base = base
        self.live = live
        self.reranker = reranker
        self.mode = mode
        self.allow_fallback = allow_fallback
        self.fallback = fallback
        self.note = note
        self.model = model or getattr(base, "model", "") or ""
        self.last_report: dict[str, Any] = {}

    def _base_routes(self) -> list[str]:
        route = getattr(self.base, "retrieval_route", "lexical")
        return [part for part in str(route).split("+") if part]

    def search(self, query: str, limit: int = 5) -> list[SearchHit]:
        if not isinstance(query, str) or not query.strip():
            raise ValueError("Knowledge query must be a non-empty string")
        if type(limit) is not int or not 1 <= limit <= 50:
            raise ValueError("Knowledge result limit must be between 1 and 50")
        rerank_enabled = self.reranker is not None
        candidate_limit = min(20, max(limit * 3, 10)) if rerank_enabled else limit
        routes = self._base_routes()
        status = "ok"
        fallback: dict | None = None
        notes = [self.note] if self.note else []
        rerank_model = getattr(self.reranker, "model", "") if rerank_enabled else ""

        try:
            base_hits = list(self.base.search(query, candidate_limit))
        except Exception as exc:
            if self.allow_fallback and self.fallback is not None:
                try:
                    base_hits = list(self.fallback.search(query, candidate_limit))
                except Exception as fallback_exc:
                    message = _safe_reason(fallback_exc)
                    self.last_report = _report(
                        mode=self.mode,
                        routes=routes,
                        rerank=rerank_enabled,
                        rerank_applied=False,
                        model=self.model,
                        rerank_model=rerank_model,
                        status="blocked",
                        fallback=None,
                        note=message,
                        hits=[],
                    )
                    raise KnowledgeUnavailable(
                        f"Knowledge provider blocked: {message}"
                    ) from fallback_exc
                routes = [
                    part
                    for part in str(getattr(self.fallback, "retrieval_route", "lexical")).split("+")
                    if part
                ]
                status = "fallback"
                fallback = {
                    "route": "base",
                    "from": getattr(self.base, "retrieval_route", "base"),
                    "reason": _safe_reason(exc),
                }
                notes.append(f"base route unavailable, using lexical fallback: {_safe_reason(exc)}")
            else:
                message = _safe_reason(exc)
                self.last_report = _report(
                    mode=self.mode,
                    routes=routes,
                    rerank=rerank_enabled,
                    rerank_applied=False,
                    model=self.model,
                    rerank_model=rerank_model,
                    status="blocked",
                    fallback=None,
                    note=message,
                    hits=[],
                )
                raise KnowledgeUnavailable(f"Knowledge provider blocked: {message}") from exc

        if self.live is not None:
            routes = [*routes, "live"]
            try:
                live_hits = list(self.live.search(query, candidate_limit))
            except Exception as exc:
                status = "fallback"
                fallback = fallback or {
                    "route": "live",
                    "from": "live",
                    "reason": _safe_reason(exc),
                }
                notes.append(f"live route unavailable: {_safe_reason(exc)}")
            else:
                if live_hits:
                    base_hits = rrf_fuse([base_hits, live_hits])[:candidate_limit]
        if self.live is None and self.mode == "hybrid" and "skipped" in self.note:
            status = "fallback"
            fallback = fallback or {
                "route": "live",
                "from": "live",
                "reason": "no-page-metadata",
            }

        rerank_applied = False
        if rerank_enabled and base_hits:
            try:
                ranked = self.reranker.score(query, base_hits)
                seen = set()
                validated = []
                for item in ranked:
                    try:
                        index, score = item
                    except (TypeError, ValueError) as exc:
                        raise ValueError("Reranker returned invalid results") from exc
                    if (
                        type(index) is not int
                        or not 0 <= index < len(base_hits)
                        or index in seen
                        or isinstance(score, bool)
                        or not isinstance(score, (int, float))
                        or not np.isfinite(score)
                    ):
                        raise ValueError("Reranker returned invalid results")
                    seen.add(index)
                    validated.append((index, float(score)))
            except Exception as exc:
                if self.allow_fallback:
                    status = "fallback"
                    fallback = fallback or {
                        "route": "rerank",
                        "from": "rerank",
                        "reason": _safe_reason(exc),
                    }
                    notes.append(f"rerank unavailable, keeping fused order: {_safe_reason(exc)}")
                    base_hits = [
                        replace(
                            hit,
                            retrieval_route=f"{hit.retrieval_route}+fallback",
                            metadata={
                                **hit.metadata,
                                "fallback": f"rerank:{_safe_reason(exc)}",
                            },
                        )
                        for hit in base_hits
                    ]
                else:
                    message = _safe_reason(exc)
                    self.last_report = _report(
                        mode=self.mode,
                        routes=[*routes, "rerank"],
                        rerank=rerank_enabled,
                        rerank_applied=False,
                        model=self.model,
                        rerank_model=rerank_model,
                        status="blocked",
                        fallback=None,
                        note=message,
                        hits=[],
                    )
                    raise KnowledgeUnavailable(f"Reranker blocked: {message}") from exc
            else:
                reranked = []
                for index, score in validated:
                    hit = base_hits[index]
                    routes_for_hit = list(hit.metadata.get("routes") or [hit.source])
                    if "rerank" not in routes_for_hit:
                        routes_for_hit.append("rerank")
                    reranked.append(
                        replace(
                            hit,
                            source="rerank",
                            score=round(score, 6),
                            retrieval_route="+".join(routes_for_hit),
                            metadata={
                                **hit.metadata,
                                "routes": routes_for_hit,
                                "reranked": True,
                                "rerank_model": rerank_model,
                                "fused_score": hit.score,
                            },
                        )
                    )
                for index, hit in enumerate(base_hits):
                    if len(reranked) >= limit:
                        break
                    if index not in seen:
                        reranked.append(hit)
                base_hits = reranked
                routes = [*routes, "rerank"]
                rerank_applied = True
        hits = base_hits[:limit]
        self.last_report = _report(
            mode=self.mode,
            routes=routes,
            rerank=rerank_enabled,
            rerank_applied=rerank_applied,
            model=self.model,
            rerank_model=rerank_model,
            status=status,
            fallback=fallback,
            note="; ".join(note for note in notes if note),
            hits=hits,
        )
        return hits


class FakeKnowledgeProvider:
    """In-process provider for route tests without external services."""

    def __init__(
        self,
        *,
        markdown: Path | None = None,
        json_file: Path | None = None,
        live_pages: list[dict] | None = None,
        lagging_pages=(),
        rerank: bool = False,
        unreachable: bool = False,
        model: str = "fake-embedding",
    ):
        if markdown is None and json_file is None and not live_pages:
            raise ValueError("Fake provider needs markdown, json_file or live_pages")
        self.unreachable = unreachable
        self.last_report: dict[str, Any] = {}
        self.mode = "hybrid" if live_pages else "lexical"
        self.model = model
        base = None
        if json_file is not None:
            base = JsonKnowledge(json_file, exclude_page_ids=lagging_pages)
        elif markdown is not None:
            docs = list(chunks(Path(markdown)))
            base = LexicalBase(Library.from_docs(docs))
        if base is None:
            base = EmptyBase()
        live = None
        if live_pages:
            pages, spans = pages_from_docs(live_pages)
            live = LiveKnowledge(pages, spans, space=None)
        reranker = LocalReranker() if rerank else None
        self.router = KnowledgeRouter(
            base,
            live=live,
            reranker=reranker,
            mode=self.mode,
            allow_fallback=False,
            model=model,
        )

    def search(self, query: str, limit: int = 5) -> list[SearchHit]:
        if self.unreachable:
            self.last_report = _report(
                mode=self.mode,
                routes=[],
                rerank=False,
                rerank_applied=False,
                model=self.model,
                rerank_model="",
                status="blocked",
                fallback=None,
                note="provider unreachable",
                hits=[],
            )
            raise KnowledgeUnavailable("Fake provider unreachable")
        hits = self.router.search(query, limit)
        self.last_report = self.router.last_report
        return hits


class BlockedKnowledge:
    """Provider placeholder that reports an explicit blocked state for every query."""

    def __init__(self, reason: str, *, mode: str = "blocked"):
        self.mode = mode
        self.model = ""
        self.reason = str(reason)[:160]
        self.last_report = _report(
            mode=mode,
            routes=[],
            rerank=False,
            rerank_applied=False,
            model="",
            rerank_model="",
            status="blocked",
            fallback=None,
            note=self.reason,
            hits=[],
        )

    def search(self, query: str, limit: int = 5) -> list[SearchHit]:
        raise KnowledgeUnavailable(self.reason)


def index_kind(db: Path) -> str:
    try:
        with np.load(db, allow_pickle=False) as saved:
            return str(saved["kind"]) if "kind" in saved else "lexical"
    except (OSError, ValueError) as exc:
        raise ValueError("Knowledge index is unreadable") from exc


def build_knowledge_provider(
    *,
    mode: str = "lexical",
    db: Path | None = None,
    root: Path | None = None,
    rerank: bool = False,
    reranker: Reranker | None = None,
    allow_fallback: bool = False,
    live: bool | None = None,
    space: str | None = "STUDIO",
) -> KnowledgeRouter:
    """Build the unified provider from a local index/db or the synthetic hybrid corpus."""
    mode = mode or "lexical"
    if mode not in {"lexical", "embedding", "hybrid"}:
        raise ValueError("Knowledge mode must be lexical, embedding or hybrid")
    if db is not None and root is not None:
        raise ValueError("Use either --db or --knowledge-root, not both")
    db = Path(db) if db is not None else None
    root = Path(root) if root is not None else None
    kind = ""
    if db is not None:
        if not db.is_file():
            raise ValueError("Knowledge index is missing")
        kind = index_kind(db)
    if rerank:
        if reranker is None:
            try:
                reranker = RemoteReranker.from_env()
            except (ValueError, RuntimeError) as exc:
                raise KnowledgeUnavailable(str(exc)) from exc

    if mode == "lexical":
        if root is not None:
            index = Library.build(root)
        elif db is not None:
            index = Library.read(db)
        else:
            index = Library.build(NOTES)
        return KnowledgeRouter(
            LexicalBase(index),
            mode="lexical",
            reranker=reranker if rerank else None,
            allow_fallback=allow_fallback,
        )

    if mode == "embedding":
        if db is None:
            raise KnowledgeUnavailable(
                "Embedding mode needs --db built with --embedding-url and --embedding-model"
            )
        if kind != "openai-compatible-embedding":
            raise KnowledgeUnavailable(
                "Knowledge index has no embeddings; rebuild it with --embedding-url and "
                "--embedding-model"
            )
        index = EmbeddingLibrary.read(db)
        fallback = LexicalBase(index.lexical) if allow_fallback else None
        return KnowledgeRouter(
            EmbeddingBase(index),
            mode="embedding",
            reranker=reranker if rerank else None,
            allow_fallback=allow_fallback,
            fallback=fallback,
            model=index.model,
        )

    # hybrid: keep the two sample corpora separate; live only applies with page metadata.
    if db is not None:
        if kind == "openai-compatible-embedding":
            index = EmbeddingLibrary.read(db)
            base = EmbeddingBase(index)
            fallback = LexicalBase(index.lexical) if allow_fallback else None
            model = index.model
            docs = index.docs
        else:
            index = Library.read(db)
            base = LexicalBase(index)
            fallback = None
            model = ""
            docs = index.docs
        pages, spans = pages_from_docs(docs)
        note = ""
        live_provider = None
        if live is not False:
            if pages and spans:
                live_provider = LiveKnowledge(pages, spans, space=space)
            else:
                note = "live route skipped: corpus has no page metadata"
        return KnowledgeRouter(
            base,
            live=live_provider,
            reranker=reranker if rerank else None,
            mode="hybrid",
            allow_fallback=allow_fallback,
            fallback=fallback,
            note=note,
            model=model,
        )

    hybrid_root = root or HYBRID_NOTES
    all_docs = list(hybrid_chunks(hybrid_root))
    local_docs = [doc for doc in all_docs if doc.get("page_id") not in set(LAGGING_PAGES)]
    if not local_docs:
        raise ValueError("No local chunks in this hybrid corpus")
    base = LexicalBase(Library.from_docs(local_docs))
    pages, spans = pages_from_docs(all_docs)
    live_provider = None
    note = ""
    if live is not False:
        live_provider = LiveKnowledge(pages, spans, space=space)
    else:
        note = "live route disabled"
    return KnowledgeRouter(
        base,
        live=live_provider,
        reranker=reranker if rerank else None,
        mode="hybrid",
        allow_fallback=allow_fallback,
        note=note,
    )


def retrieval_report(provider, evidence=None) -> dict[str, Any]:
    """Return a sanitized retrieval summary for author/maintenance outputs."""
    report = getattr(provider, "last_report", None) if provider is not None else None
    if isinstance(report, dict) and report:
        return clean_metadata(dict(report))
    hits = [normalize_hit(item) for item in (evidence or [])]
    routes: list[str] = []
    for hit in hits:
        for route in hit.retrieval_route.split("+"):
            if route and route not in routes:
                routes.append(route)
    if provider is None:
        mode = "lexical" if hits else "disabled"
        status = "ok" if hits else "disabled"
    else:
        mode = str(getattr(provider, "mode", "external") or "external")
        status = "ok"
    return _report(
        mode=mode,
        routes=routes,
        rerank=any(hit.source == "rerank" for hit in hits),
        rerank_applied=any(hit.source == "rerank" for hit in hits),
        model=str(getattr(provider, "model", "") or ""),
        rerank_model="",
        status=status,
        fallback=None,
        note="",
        hits=hits,
    )
