# Architecture: how the spec maps to this prototype

!!! note "Why the pipeline starts from exports"
    PCST does not ask a model to report on its own conversation; it reads the chat app's export, the record of
    what was said, and treats any model's self-report as a claim to check against it. The reasoning is in
    [Why not just ask the model?](why.md).

The three specs describe an enterprise platform (Postgres, Neo4j, Qdrant, Redis, S3, Kubernetes, SSO). This
prototype builds the part that the thesis depends on, for a single user, and leaves the infrastructure for when
the numbers justify it. Every layer of the RFC's model exists here in its simplest working form.

```
transcript (OpenAI / Anthropic / text / JSONL)
   │  events.py          ingestion + normalisation -> Event(e0..eN)
   ▼
extract/rules.py        deterministic extractor (default, offline)
extract/llm.py          LLM extractor (JSON-only, scrubbed input, validated output)
   │
   ▼  schema.py          canonical IR: PCS := (G, C, D, Q, P, X, A, K, T)
governance.py           secret redaction, conflict detection + arbitration, eligibility
   │
store.py                SQLite: immutable versions, events, transfer audit log
   │
compile.py              intent-aware ranking, budgeted packing, degradation report
coverage.py             safety net (what the state misses, verbatim) and the coverage check
   │
adapters/               anthropic (XML system) | openai (developer md) | local (Ollama/vLLM) | json
   │
transfer.py             REQUEST -> ELIGIBILITY -> PLAN -> VALIDATE -> RENDER, explicit failures
   │
providers.py            stdlib clients; `pcst send --fold-back` feeds replies back into state (FR-063)
```

## Spec element -> code

| spec | where | status |
|---|---|---|
| PCS state model (RFC 11.1) | `schema.py` | done: 9 entity types, provenance on every entity |
| Continuity classes I/II/III (RFC 11.3) | `schema.py` validators | done: hard constraints, blocking questions and blocked steps are Class I automatically |
| Supersession, not overwrite (TDS 10.9) | `Entity.supersedes / superseded_by`, extractor | done |
| Decision rationale only, no reasoning traces (TDS 7.8) | `Decision.rationale`, extractor evidence quotes | done |
| Namespaced extensions (RFC 13.9) | `Entity.extensions` | done, validated |
| Versioning (FR-031, RFC 13.10) | `store.py` immutable versions; `SCHEMA_VERSION` | done; no migration tooling yet |
| JSON Schema contract (NFR-051) | `pcst schema` | done |
| Ingestion from multiple formats (FR-001/002) | `events.py` | done for OpenAI, Anthropic, text, JSONL; no browser capture |
| Incremental ingestion (FR-003) | `pcst update`, `extract(base=...)` | done for rules; LLM re-extracts in full |
| Provenance + confidence (FR-020/021) | `Provenance` | done |
| Conflict detection + arbitration (FR-022/023, RFC 15.6) | `governance.py` | basic: polarity contradictions flagged and surfaced; preference conflicts auto-resolved by authority > validated > confidence > recency |
| Secret detection (SEC-004) | `governance.scrub_text` | done, regex-based; applied before storage, before LLM extraction and to verbatim fill |
| Transfer restrictions + eligibility (RFC 12.5, GOV-006) | `check_eligibility` | done: ALLOW / ALLOW_WITH_MODIFICATION / DENY |
| Restricted artifacts withheld from hosted targets | `check_eligibility` + planner | done |
| Transfer intents (RFC 12.4) | `compile.INTENT_ORDER` | done: section order and priority per intent |
| Budgeted compression, protected never dropped (RFC 18.4) | `compile.build_plan` | done; overflow explicit; `--strict` fails instead |
| Degradation report (RFC 18.9) | `TransferPlan.degradation_report` | done, also rendered into the payload |
| Adapters (RFC 14.6) | `adapters/` | done for Anthropic, OpenAI, OpenAI-compatible local, JSON |
| Explicit failure (INV-006) | `transfer.py` | done |
| Audit (INV-003) | `PCSDocument.audit`, `transfers` table | done |
| Fidelity model (RFC 16) | `fidelity.py` | done: per-dimension, drift classes, protected penalty |
| Golden scenario evaluation (RFC 24.9) | `bench/` + `scenarios/` | done offline; behavioral harness ready, not run |
| Artifact-first continuity for media (PRAS 10.6, RFC 14.3 capability envelope) | `media.py`, `compile.py`, `adapters/` | done: content-addressed store, derive-once cache, native vs derived delivery per target, see MULTIMODAL.md |
| Graph store, vector retrieval, Redis, S3, multi-tenancy, SSO, RBAC | n/a | deliberately deferred: single-user v0, the state fits in one JSON document |

## Design choices worth knowing

- **One portable file.** `pcst export` writes the whole state as one validated JSON document. That file *is* the
  model-independence: any machine and any model can pick the task up from it, and nothing depends on a vendor's
  memory feature.
- **User authority.** Only user and system turns create constraints and decisions. An assistant proposal becomes a
  decision only when the user accepts it, and it is marked `accepted-proposal` with lower confidence.
- **Tool output is evidence, not authority.** It can create progress and artifacts, never constraints.
- **Artifacts are references.** Payloads carry names and paths, not content (`accessible=false`), so restricted
  data can't ride along by accident.
- **The planner decides what, adapters decide how.** Adapters can't drop anything, so provider quirks can't silently
  lose protected state.
- **Safety net.** On by default (`pcst.coverage`): after the state, every part of the conversation the state
  doesn't already cover goes word for word, scrubbed, and a coverage check confirms every user sentence and
  attachment is in the final text. No budget by default; with one, what didn't fit is listed by name.

## What I'd build next, in order

1. Run the LLM extractor and the behavioral harness with a real key; decide the thesis on those numbers.
2. Chunked LLM extraction with merge into the existing state (today it re-extracts the whole transcript).
3. A small validation UI or `pcst edit` so you can confirm or correct extracted items (`validated=true`,
   `origin=human_edit`), which the arbitration already ranks highest.
4. Real transcripts from your own work as a third held-out split.
5. Only then: Postgres + pgvector for many sessions, and retrieval across sessions.

## Product surfaces (0.5)

Everything below sits on the same IR, store, governance and planner; none of it has its own copy of the state.

| module | role |
|---|---|
| `config.py` | `~/.pcst` home, `config.json`, detection of keys and Ollama, extractor choice with rule fallback |
| `importers.py` | ChatGPT export (zip or conversations.json, mapping tree, images, attachments), Claude.ai export, Google Takeout Gemini activity, pasted chat-page text |
| `ops.py` | the operations every surface calls: capture, update, list, state, search, edit, save_structured, handoff |
| `handoff.py` | paste-ready text per web target (Claude XML, ChatGPT/Gemini markdown, compact local), clipboard, media export |
| `mcp_server.py` | MCP over stdio: tools, prompts, resources; the host model writes state through `save_structured` |
| `connect.py` | config snippets and `--write` for Claude Desktop, Claude Code, Cursor, VS Code, Windsurf |
| `webui.py`, `webui/index.html` | localhost UI (stdlib HTTP server, per-launch token, Host check, CSP), vanilla JS |

The `sources` table maps an export conversation (`chatgpt:<id>`) to its session, so capturing the same export
again updates the session instead of creating a duplicate.
