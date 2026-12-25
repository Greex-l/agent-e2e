"""Hybrid retrieval demo: local vector index plus simulated live full-text route.

The algorithm mirrors the private design: local vector top-k, a live full-text
query route, reciprocal rank fusion, a page-level fallback for pages missing from
the local index, and an optional reranker switch. The corpus, live route and
reranker are local and deterministic so the ablation runs offline.
"""

import hashlib
import html
import json
import math
import re
import time
from collections import Counter
from pathlib import Path

import numpy as np

from .retrieval import terms

NOTES = Path(__file__).with_name("hybrid_notes")
LAGGING_PAGES = ("KB-105",)
RRF_K = 60
_PAGE_RE = re.compile(
    r"^<!--\s*page:\s*(?P<page_id>[A-Z0-9-]+)\s*\|\s*title:\s*(?P<title>[^|]+?)\s*\|"
    r"\s*updated:\s*(?P<updated>[0-9-]+)\s*\|\s*space:\s*(?P<space>[A-Z]+)\s*-->$"
)


def chunks(root: Path = NOTES):
    """Yield heading-aware chunks with page metadata and line ranges."""
    root = Path(root)
    if not root.is_dir():
        raise ValueError("Hybrid corpus directory is missing")
    for path in sorted(root.rglob("*.md")):
        relative = path.relative_to(root)
        if any(part.startswith(".") for part in relative.parts):
            continue
        lines = path.read_text(encoding="utf-8-sig").splitlines()
        if not lines:
            continue
        meta = _PAGE_RE.match(lines[0].strip())
        if not meta:
            raise ValueError(f"Hybrid note needs page metadata: {relative.as_posix()}")
        page_id = meta.group("page_id")
        title = meta.group("title").strip()
        updated = meta.group("updated")
        space = meta.group("space")
        heading = title
        stack: list[tuple[int, str]] = []
        hierarchy = [title]
        block: list[str] = []
        start = 2
        for number, line in enumerate([*lines[1:], "# end"], 2):
            heading_match = re.match(r"^(#{1,6})\s+(.+)", line)
            if heading_match or sum(map(len, block)) + len(line) > 1100:
                content = "\n".join(block).strip()
                if content:
                    yield {
                        "file": relative.as_posix(),
                        "line": start,
                        "end": number - 1,
                        "section": heading,
                        "text": content,
                        "fingerprint": hashlib.sha256(content.encode()).hexdigest()[:12],
                        "page_id": page_id,
                        "title": title,
                        "updated": updated,
                        "space": space,
                        "hierarchy": list(hierarchy),
                        "char_len": len(content),
                        "url": f"kb://{page_id}",
                    }
                block = []
                start = number
            if heading_match:
                level = len(heading_match.group(1))
                heading = heading_match.group(2).strip()
                while stack and stack[-1][0] >= level:
                    stack.pop()
                stack.append((level, heading))
                hierarchy = [title] + [item[1] for item in stack]
                start = number + 1
            else:
                block.append(line)


def _pages(root: Path):
    pages: dict[str, dict] = {}
    for chunk in chunks(root):
        page = pages.setdefault(
            chunk["page_id"],
            {
                "page_id": chunk["page_id"],
                "title": chunk["title"],
                "updated": chunk["updated"],
                "space": chunk["space"],
                "url": chunk["url"],
                "text": "",
            },
        )
        page["text"] += ("\n" if page["text"] else "") + chunk["section"] + "\n" + chunk["text"]
    return pages


class LiveSearch:
    """Simulated live full-text route with a CQL-like query syntax."""

    def __init__(self, pages: dict[str, dict], reachable: bool = True):
        self.pages = pages
        self.reachable = reachable

    def cql_search(self, cql: str, limit: int = 10):
        if not self.reachable:
            return [], False, "unreachable"
        space_match = re.search(r"space=([A-Za-z0-9_-]+)", cql)
        text_match = re.search(r'text~"([^"]*)"', cql)
        space = space_match.group(1).upper() if space_match else None
        query = text_match.group(1) if text_match else cql
        query_terms = Counter(terms(query))
        if not query_terms:
            return [], True, "HTTP 200"
        scored = []
        for page in self.pages.values():
            if space and page["space"].upper() != space:
                continue
            haystack = Counter(terms(page["title"] + " " + page["text"]))
            title_terms = set(terms(page["title"]))
            score = 0.0
            for token in query_terms:
                count = haystack.get(token, 0)
                if count:
                    score += (1.0 + math.log1p(count)) * (3.0 if token in title_terms else 1.0)
            if score > 0:
                scored.append((score, page))
        scored.sort(key=lambda item: (-item[0], item[1]["page_id"]))
        pages = [
            {
                "page_id": page["page_id"],
                "title": page["title"],
                "updated": page["updated"],
                "url": page["url"],
                "excerpt": page["text"][:200].strip(),
            }
            for _score, page in scored[:limit]
        ]
        return pages, True, "HTTP 200"


class HybridIndex:
    def __init__(
        self,
        chunks_list,
        words,
        counts,
        basis,
        pages,
        live: LiveSearch,
        lagging=(),
    ):
        self.chunks = list(chunks_list)
        self.words = list(words)
        self.counts = counts
        self.basis = basis
        self.pages = pages
        self.live = live
        self.lagging = tuple(lagging)
        self.lookup = {word: index for index, word in enumerate(self.words)}
        self.lengths = counts.sum(axis=1)
        self.idf = np.log((len(self.chunks) + 1) / (1 + (counts > 0).sum(axis=0))) + 1
        vectors = (np.log1p(counts) * self.idf) @ basis
        self.vectors = vectors / np.maximum(1e-10, np.linalg.norm(vectors, axis=1, keepdims=True))
        self.page_best: dict[str, list[int]] = {}
        for index, chunk in enumerate(self.chunks):
            self.page_best.setdefault(chunk["page_id"], []).append(index)

    @classmethod
    def build(cls, root: Path = NOTES, lagging=LAGGING_PAGES, reachable: bool = True):
        all_pages = _pages(root)
        lag = set(lagging)
        local = [chunk for chunk in chunks(root) if chunk["page_id"] not in lag]
        if not local:
            raise ValueError("No local chunks in this hybrid corpus")
        rows = [
            Counter(terms(chunk["section"] + " " + chunk["section"] + " " + chunk["text"]))
            for chunk in local
        ]
        freq = Counter(term for row in rows for term in row)
        words = [word for word, _ in freq.most_common(4096)]
        lookup = {word: index for index, word in enumerate(words)}
        counts = np.zeros((len(rows), len(words)), dtype=np.float32)
        for index, row in enumerate(rows):
            for token, number in row.items():
                if token in lookup:
                    counts[index, lookup[token]] = number
        weights = np.log1p(counts) * (np.log((len(rows) + 1) / (1 + (counts > 0).sum(axis=0))) + 1)
        rank = min(32, max(1, round(len(rows) * 0.7)), len(words))
        if min(weights.shape) > 96:
            sketch = weights @ np.random.default_rng(13).standard_normal((len(words), rank + 8))
            q, _ = np.linalg.qr(sketch)
            weights = q.T @ weights
        _, _, vt = np.linalg.svd(weights, full_matrices=False)
        basis = vt[:rank].T
        return cls(
            local, words, counts, basis, all_pages, LiveSearch(all_pages, reachable), lagging
        )

    def vector_search(self, query: str, k: int = 20):
        tokens = Counter(terms(query))
        ids = [self.lookup[token] for token in tokens if token in self.lookup]
        if not ids:
            return []
        q = np.array([tokens[self.words[index]] for index in ids], dtype=np.float32)
        vector = (np.log1p(q) * self.idf[ids]) @ self.basis[ids]
        norm = np.linalg.norm(vector)
        if norm < 1e-10:
            return []
        cosine = self.vectors @ (vector / norm)
        order = np.argsort(-cosine, kind="stable")
        return [(int(index), float(cosine[index])) for index in order[:k] if cosine[index] > 1e-6]

    @staticmethod
    def rrf(list_a, list_b, k60: int = RRF_K):
        fused: dict[int, float] = {}
        for ranks in (list_a, list_b):
            for rank, item in enumerate(ranks):
                fused[item] = fused.get(item, 0.0) + 1.0 / (k60 + rank + 1)
        return sorted(fused.items(), key=lambda pair: -pair[1])

    def rerank(self, query: str, candidate_ids):
        query_terms = Counter(terms(query))
        if not query_terms:
            return [(index, 0.0) for index in candidate_ids]
        scored = []
        for index in candidate_ids:
            chunk = self.chunks[index]
            heading_terms = set(terms(chunk["title"] + " " + chunk["section"]))
            haystack = Counter(terms(chunk["title"] + " " + chunk["section"] + " " + chunk["text"]))
            score = 0.0
            for token, weight in query_terms.items():
                count = haystack.get(token, 0)
                if count:
                    score += min(weight, 3) * count * (2.0 if token in heading_terms else 1.0)
            scored.append((index, float(score)))
        scored.sort(key=lambda pair: (-pair[1], pair[0]))
        return scored

    def search(self, query: str, k: int = 5, *, rerank: bool = False, no_cql: bool = False):
        started = time.perf_counter()
        vector = self.vector_search(query, 20)
        vector_top1 = vector[0][1] if vector else 0.0
        vector_ids = [index for index, _score in vector]
        fused_ids = list(vector_ids)
        cql_pages, reachable, note = [], True, ""
        if not no_cql:
            escaped = query.replace('"', " ")
            cql_pages, reachable, note = self.live.cql_search(
                f'type=page AND space=STUDIO AND text~"{escaped}"', 10
            )
            if reachable:
                vector_rank = {index: rank for rank, (index, _score) in enumerate(vector)}
                cql_ranked = []
                for page in cql_pages:
                    local = self.page_best.get(str(page["page_id"]))
                    if local:
                        cql_ranked.append(min(local, key=lambda index: vector_rank.get(index, 999)))
                if cql_ranked:
                    fused_ids = [index for index, _score in self.rrf(vector_ids, cql_ranked)]
        if rerank and fused_ids:
            ranked = self.rerank(query, fused_ids)
        else:
            ranked = [(index, 0.0) for index in fused_ids]
        results = []
        for index, score in ranked[:k]:
            chunk = self.chunks[index]
            results.append(
                {
                    "source": "rerank" if rerank else "rrf",
                    "score": round(score, 3),
                    "title": chunk["title"],
                    "hierarchy": chunk["hierarchy"],
                    "section": chunk["section"],
                    "updated": chunk["updated"],
                    "url": chunk["url"],
                    "char_len": chunk["char_len"],
                    "text": chunk["text"],
                    "page_id": chunk["page_id"],
                    "file": chunk["file"],
                    "line": chunk["line"],
                    "end": chunk["end"],
                }
            )
        if not no_cql and reachable:
            local_pages = set(self.page_best)
            for page in cql_pages:
                if str(page["page_id"]) not in local_pages:
                    results.append(
                        {
                            "source": "cql_page",
                            "score": None,
                            "title": page["title"],
                            "hierarchy": [],
                            "section": "",
                            "updated": page["updated"],
                            "url": page["url"],
                            "char_len": None,
                            "text": page["excerpt"],
                            "page_id": page["page_id"],
                        }
                    )
        meta = {
            "latency_s": round(time.perf_counter() - started, 4),
            "vector_top1": round(vector_top1, 3),
            "cql_used": bool(cql_pages) and reachable and not no_cql,
            "cql_note": note if not reachable else "",
        }
        return results, meta


EVAL_QUERIES = [
    {"query": "apply PAPER10 offer code discount total", "expected": ["KB-101"]},
    {"query": "cleanup owned basket verify 404", "expected": ["KB-102"]},
    {"query": "create draft order studio workspace", "expected": ["KB-103"]},
    {"query": "pagination next page duplicate rows", "expected": ["KB-104"]},
    {"query": "returns policy within 30 days receipt", "expected": ["KB-105"]},
    {"query": "loading overlay intercepts pointer events", "expected": ["KB-104"]},
    {"query": "search request dropped unavailable", "expected": ["KB-103"]},
    {"query": "studio workspace tenant layout", "expected": ["KB-103"]},
]

VARIANTS = {
    "vector": {"no_cql": True, "rerank": False},
    "hybrid": {"no_cql": False, "rerank": False},
    "hybrid+rerank": {"no_cql": False, "rerank": True},
}


def evaluate(index: HybridIndex | None = None, queries: list[dict] | None = None):
    index = index or HybridIndex.build()
    queries = list(queries or EVAL_QUERIES)
    report = {
        "corpus": {
            "pages": len(index.pages),
            "chunks": len(index.chunks),
            "lagging": sorted(set(index.pages) - set(index.page_best)),
        },
        "queries": [],
        "variants": {},
    }
    per_variant: dict[str, list[dict]] = {name: [] for name in VARIANTS}
    for item in queries:
        row = {"query": item["query"], "expected": item["expected"], "variants": {}}
        for name, options in VARIANTS.items():
            results, meta = index.search(item["query"], 5, **options)
            rank = next(
                (
                    position
                    for position, result in enumerate(results, 1)
                    if result["page_id"] in item["expected"]
                ),
                None,
            )
            fresh = any(
                result["source"] == "cql_page" and result["page_id"] in item["expected"]
                for result in results
            )
            metrics = {
                "rank": rank,
                "top1": rank == 1,
                "hit_at_3": rank is not None and rank <= 3,
                "found": rank is not None,
                "mrr": round(1.0 / rank, 4) if rank else 0.0,
                "fresh_page_found": fresh,
                "top_page": results[0]["page_id"] if results else None,
                "sources": [result["source"] for result in results],
                "cql_used": meta["cql_used"],
                "cql_note": meta["cql_note"],
            }
            row["variants"][name] = metrics
            per_variant[name].append(metrics)
        report["queries"].append(row)
    for name, rows in per_variant.items():
        total = max(1, len(rows))
        report["variants"][name] = {
            "queries": len(rows),
            "top1": round(sum(row["top1"] for row in rows) / total, 3),
            "hit_at_3": round(sum(row["hit_at_3"] for row in rows) / total, 3),
            "found": round(sum(row["found"] for row in rows) / total, 3),
            "mrr": round(sum(row["mrr"] for row in rows) / total, 3),
            "fresh_page_found": sum(row["fresh_page_found"] for row in rows),
        }
    return report


def write_eval(report: dict, out: Path):
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    json_path = out / "hybrid-eval.json"
    json_path.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    lines = [
        "# Hybrid retrieval ablation",
        "",
        f"Corpus: {report['corpus']['pages']} pages, {report['corpus']['chunks']} local chunks; "
        f"lagging pages: {', '.join(report['corpus']['lagging']) or 'none'}.",
        "",
        "| Variant | Top-1 | Hit@3 | Found | MRR | Fresh page found |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for name, row in report["variants"].items():
        lines.append(
            f"| {name} | {row['top1']} | {row['hit_at_3']} | {row['found']} | {row['mrr']} "
            f"| {row['fresh_page_found']} |"
        )
    lines.extend(
        [
            "",
            "| Query | Expected | Variant | Rank | Top page | CQL |",
            "| --- | --- | --- | --- | --- | --- |",
        ]
    )
    for item in report["queries"]:
        for name, row in item["variants"].items():
            lines.append(
                f"| {item['query']} | {', '.join(item['expected'])} | {name} | {row['rank']} "
                f"| {row['top_page']} | {row['cql_used']} |"
            )
    lines.append("")
    markdown_path = out / "report.md"
    markdown_path.write_text("\n".join(lines), encoding="utf-8")
    variant_rows = "".join(
        f"<tr><td>{html.escape(name)}</td><td>{row['top1']}</td><td>{row['hit_at_3']}</td>"
        f"<td>{row['found']}</td><td>{row['mrr']}</td><td>{row['fresh_page_found']}</td></tr>"
        for name, row in report["variants"].items()
    )
    query_rows = "".join(
        "<tr>"
        f"<td>{html.escape(item['query'])}</td>"
        f"<td>{html.escape(', '.join(item['expected']))}</td>"
        + "".join(
            f"<td>{row['rank'] if row['rank'] is not None else '—'} / "
            f"{html.escape(str(row['top_page'] or '—'))}</td>"
            for row in item["variants"].values()
        )
        + "</tr>"
        for item in report["queries"]
    )
    variants = list(report["variants"])
    html_path = out / "index.html"
    html_path.write_text(
        "<!doctype html><html lang='en'><meta charset='utf-8'>"
        "<meta name='viewport' content='width=device-width,initial-scale=1'>"
        "<title>Hybrid retrieval ablation</title>"
        "<style>body{font:16px/1.5 system-ui;margin:6vh auto;width:min(92%,980px);"
        "background:#f1f5f4;color:#17343a}table{border-collapse:collapse;width:100%;"
        "background:#fff;margin:18px 0}th,td{border:1px solid #d5dfdf;padding:8px;text-align:left}"
        "th{background:#e7efed}code{color:#446574}</style>"
        "<h1>Hybrid retrieval ablation</h1>"
        f"<p>Corpus: {report['corpus']['pages']} pages · {report['corpus']['chunks']} local chunks · "
        f"lagging: {html.escape(', '.join(report['corpus']['lagging']) or 'none')}</p>"
        "<h2>Variants</h2><table><tr><th>Variant</th><th>Top-1</th><th>Hit@3</th>"
        "<th>Found</th><th>MRR</th><th>Fresh page found</th></tr>"
        f"{variant_rows}</table>"
        "<h2>Per query</h2><table><tr><th>Query</th><th>Expected</th>"
        + "".join(f"<th>{html.escape(name)} rank / top page</th>" for name in variants)
        + f"</tr>{query_rows}</table>"
        "<p>Local synthetic corpus and deterministic routes. Rerank is an opt-in local "
        "lexical reranker, not a trained cross-encoder.</p></html>",
        encoding="utf-8",
    )
    return {"json": json_path, "markdown": markdown_path, "html": html_path}
