# PCST: Portable Conversational State Transfer

Move a task from one model to another without losing what matters, and without piling up markdown "memory" files.

PCST reads a working session (an OpenAI, Anthropic or plain-text transcript), extracts its **operational state**
as typed, versioned objects with provenance, and renders that state for whichever model continues the work:

```
PCS := (G, C, D, Q, P, X, A, K, T)
goals · hard constraints · settled decisions (with what was ruled out) · open questions and blockers ·
progress · dependencies · artifacts · capability assumptions · trust and governance metadata
```

The test of a transfer is not whether the next model saw the same words. It is whether it still honours
"accuracy over speed", doesn't reopen last week's decision, and doesn't start work that waits on someone else.

## Status

A working prototype for one user. Everything runs offline with no API key. Real-model paths exist behind env vars.

| part | state |
|---|---|
| Canonical IR, JSON Schema, versioned store, export/import | working |
| Rule extractor (offline) | working, but generalises poorly (see results) |
| LLM extractor (Anthropic, OpenAI, local) | implemented and tested with a mock; **not yet benchmarked** |
| Governance: secret scrubbing, restrictions, conflicts | working |
| Adapters: Anthropic, OpenAI, Ollama/vLLM, JSON | working |
| Offline fidelity benchmark vs 4 baselines | working, results below |
| Behavioral benchmark against a real model | implemented; **not run** (no key in the build environment) |
| Multimodal: images, audio, PDFs, video in chats | working; PDF extraction real, image/audio derivation via vision/speech models (benchmarked with fixtures) |

## Results so far (offline, payload-level; full detail in [docs/EVALUATION.md](docs/EVALUATION.md))

Long sessions, 512-token budget for the carried context, fidelity on held-out scenarios the extractor never saw:

| strategy | fidelity | protected items kept | secrets leaked |
|---|---|---|---|
| replay, most recent turns | 0.33 | 50% | yes |
| replay, first turn + recent | 0.70 | 89% | yes |
| extractive summary | 0.49 | 50% | yes |
| PCST, rule extractor | 0.51 | 78% | no |
| PCST, rule extractor + verbatim fill | **0.77** | 89% | no |
| PCST, perfect extraction (ceiling) | **1.00** | 100% | no |

What this says:

1. **The representation works.** With correct state, PCST keeps every protected item, never reverses a decision,
   never leaks a secret and refuses forbidden targets, in about 400 tokens. A transcript needs ~4x the tokens to
   carry the same content, and still leaks.
2. **Extraction is the bottleneck.** Hand-written rules score 0.97 on the scenarios they were developed on and
   0.20 to 0.32 on scenarios written afterwards, across two rounds. The LLM extractor is the path; its numbers are
   the next measurement.
3. **Use `--fill` today.** State first, then verbatim turns with whatever budget is left, secrets scrubbed. It beats
   the best transcript baseline on unseen data and is the only strategy that reaches 1.0 at full budget.

These are lexical, payload-level measurements on 17 scenarios written by one author. They tell you whether the
next model *receives* the right state, not whether it *acts* on it. See the limits section in EVALUATION.md.

## Multimodal chats

Screenshots, whiteboard photos, voice notes and PDFs are stored once by hash, turned into text once (OCR and
captions, speech-to-text, PDF text), and mined for state like any other turn. A rule that only appears in a
screenshot is still a hard constraint, with provenance pointing at the image. Each target gets the original
when it can read that medium and the derived text when it can't, and the transfer report says which.
An image whose text shows a secret is never sent as an original. Details and results: [docs/MULTIMODAL.md](docs/MULTIMODAL.md).

## Install

```bash
python -m venv .venv && . .venv/bin/activate
pip install -e ".[dev]"        # includes pypdf for PDF text; plain `pip install -e .` works without it
pytest -q
```

Python 3.10+. Dependencies: `pydantic`, `pyyaml`. Provider calls use the standard library.

## Use

```bash
# 1. capture a session (any supported export format)
pcst ingest examples/billing_part1.anthropic.json -s billing --title "Billing retry refactor" --source anthropic

# 2. keep it current as the work continues (state is updated, not rebuilt)
pcst update examples/billing_part2.openai.json -s billing

# 3. look at it, and at what changed
pcst show billing            # current state, with classes, status and confidence
pcst show billing --all      # include superseded items
pcst diff billing 1 2

# 4. hand it to another model
pcst render billing -t openai -i PROVIDER_MIGRATION -b 800 --fill -m "Write the schedule constants"
pcst render billing -t anthropic --format request -o request.json    # exact API request body
pcst send billing -t anthropic -m "Continue with next_attempt_at()" --fold-back   # needs ANTHROPIC_API_KEY

# 5. carry it anywhere as one file
pcst export billing -o billing.pcs.json
pcst import billing.pcs.json --session billing-laptop
pcst schema -o pcs.schema.json
```

Targets: `anthropic`, `openai`, `local` (any OpenAI-compatible server: Ollama, vLLM, llama.cpp), `json`.
Intents: `SESSION_RESUME`, `PROVIDER_MIGRATION`, `AGENT_HANDOFF`, `COMPLIANCE_ESCALATION`.
State lives in `./.pcst/pcst.sqlite`, or under `$PCST_HOME`.

LLM extraction: `pcst ingest chat.json -s s1 --extractor llm --provider anthropic` (or `openai`, `local`).

| variable | used for |
|---|---|
| `ANTHROPIC_API_KEY`, `PCST_ANTHROPIC_BASE_URL` | Anthropic extractor, `send`, benchmarks |
| `OPENAI_API_KEY`, `OPENAI_BASE_URL` | OpenAI |
| `PCST_LOCAL_BASE_URL` (default `http://localhost:11434/v1`), `PCST_LOCAL_API_KEY` | Ollama, vLLM, llama.cpp |

## Benchmarks

```bash
pcst bench                                              # offline, ~3 s, writes results/REPORT.md
pcst bench --extractor llm --provider anthropic --out results/llm
pcst bench-behavior --provider anthropic --split heldout_v1,heldout_v2
pcst bench-multimodal                                   # facts that live only in images, audio and PDFs
```

Scenarios are YAML in `scenarios/`: a transcript, the gold state with anchors, and behavioral probes.
Add your own real sessions there as a new split; that is the most valuable next dataset.

## Layout

```
src/pcst/
  schema.py        canonical IR (Pydantic) and JSON Schema
  events.py        transcript parsers (text and media parts), token estimate
  media.py         content-addressed media store, derivers (vision, speech, video, PDF), derivation cache
  extract/         rules.py (v2), rules_v1.py (frozen), llm.py
  governance.py    secrets, conflicts, arbitration, eligibility
  compile.py       intent-aware, budgeted planning
  adapters/        provider renderers
  transfer.py      governed transfer lifecycle
  store.py         SQLite store and audit log
  providers.py     Anthropic / OpenAI / local / mock clients
  fidelity.py      RFC 16 fidelity model
  baselines.py     replay and summary baselines
  bench/           scenario loader, padding, runner, behavior harness, report
  cli.py
scenarios/         dev, heldout_v1, heldout_v2, multimodal (with media/)
results/           benchmark output (REPORT.md, JSON)
docs/              EVALUATION.md, ARCHITECTURE.md
```

## Docs

- [docs/EVALUATION.md](docs/EVALUATION.md): method, full results, limits, and the decision rule for the thesis
- [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md): how the PRAS, RFC and TDS map to this code, and what was deferred
- [docs/MULTIMODAL.md](docs/MULTIMODAL.md): images, audio, PDFs and video: design, usage, results, limits
