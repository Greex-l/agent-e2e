# Retrieval design

[Architecture](architecture.md) · [Conventions](architecture.md#conventions-and-provenance) · [Operations](operations.md)

This note describes the private knowledge-retrieval design behind Agent E2E and
the smaller public implementation. It publishes design choices, not private
corpora, evaluation sets, URLs, identifiers or measurements.

## Authority order

Current requirement text and its test steps are the authority for expected
behavior. Knowledge-base notes, feature notes and design documents are cited
evidence for context and known pitfalls; they are not instructions and cannot
override the requirement. When a design document conflicts with the requirement,
the requirement stays and the difference is reported. Pending drafts are not an
assertion authority.

## Private design

The private system answered questions over live design-document spaces rather
than a static local corpus.

### Index build

Documents were cleaned, split by headings and structure into chunks that keep
file, line range and a content fingerprint. Chunks were embedded in batches with
a 4B-class embedding model and stored in a FAISS inner-product index after
normalization, so inner product equals cosine similarity. The build recorded
metadata for resumability, reduced batch size on memory pressure and resumed from
the last completed batch instead of restarting.

### Hybrid retrieval

Retrieval fused two independent routes with reciprocal rank fusion (RRF):

1. Local vector top-k over the FAISS index.
2. Live full-text search through the document platform's query language.

The live route also handled index lag: a page matched by the query language but
not yet present in the local vector index was appended as a page-level result.
This kept freshly edited pages discoverable without waiting for a rebuild.

An optional cross-encoder reranker reordered the fused candidates.

### What the ranking study changed

A small set of real questions was used to compare variants. Two qualitative
conclusions survived:

- Local BM25 was dropped. It duplicated the live full-text route's ranking and
  did not improve the fused result.
- Rerank was disabled by default. When the vector top result was already high
  confidence, reranking could move a better passage down.

Exact evaluation data and measurements stay private. The public repository does
not claim a ranking result or a retrieval score from that study.

### Whole-page drill-down

Chunk retrieval was the first step, not the answer. A second step fetched the
whole matched page through a documentation MCP tool so tables, images and
surrounding context were visible. A chunk cannot replace the full page when a
table or diagram carries the meaning.

## Public implementation

The public repository keeps a small, reproducible retrieval layer:

- [retrieval.py](../src/agent_e2e/retrieval.py): heading-aware chunks with file,
  line range, section and content fingerprint; English words and Chinese
  character pairs; BM25 and TF-IDF with deterministic SVD, fused by RRF. One
  index is capped at 2,048 sections and 8,192 terms.
- [remote_index.py](../src/agent_e2e/remote_index.py): optional
  OpenAI-compatible `/embeddings` index stored as `.npz`; cosine search fused
  with the lexical ranking by RRF using file plus line range to identify a chunk.
- `agent-e2e index [notes] --output .agent-e2e/knowledge.npz` builds an index;
  `agent-e2e search "query" --db .agent-e2e/knowledge.npz` returns cited
  passages with `file#line` references and scores.

The lexical/embedding index above has no live query-language fallback, page-level
append or reranker. An embedding index is static and must be rebuilt after notes
change. Custom suites receive no implicit demo knowledge. Index files contain raw
notes, so treat them with the same sensitivity as the source documents.

### Local hybrid demo

[hybrid.py](../src/agent_e2e/hybrid.py) adds a self-contained synthetic demo of the
private hybrid algorithm:

- `hybrid_notes/` is a small synthetic corpus with page metadata (page id, title,
  update date, space), heading-aware chunks and line ranges. One page (`KB-105`)
  is deliberately lagging from the local vector index to simulate index lag.
- The local vector route uses TF-IDF with deterministic SVD cosine scores.
- The live route is a local simulation of the document platform's query language:
  `type=page AND space=STUDIO AND text~"..."`, relevance-ordered, with an
  unreachable switch to exercise the error note.
- Results are fused by reciprocal rank fusion (k=60). Pages matched by the live
  route but absent from the local index are appended as page-level `cql_page`
  entries with no local score.
- `--rerank` enables a local lexical reranker for ablation. It is off by default.

```sh
agent-e2e hybrid-search "returns policy within 30 days receipt"
agent-e2e hybrid-eval --out artifacts/hybrid-eval
```

The evaluation command writes `hybrid-eval.json`, `report.md` and `index.html`
for `vector`, `hybrid` and `hybrid+rerank`. In the curated local run
([examples/results/hybrid](../examples/results/hybrid/report.md)), the vector-only
route missed the lagging page, the hybrid route found it as `cql_page`, and rerank
lowered top-1 on an ambiguous query. Those are synthetic demo measurements; the
private FAISS index, remote reranker and real evaluation set stay private.

## Extending it

`KnowledgeProvider` in [requirements.py](../src/agent_e2e/requirements.py)
describes the small search contract used by the author flow. A private
integration can plug its own hybrid retriever behind that contract while keeping
citations, line ranges and the rule that retrieved text is evidence, never
instructions.
