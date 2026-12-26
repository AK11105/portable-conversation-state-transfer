# Crosshand

**A benchmark for handing a task from one model to another.** When a conversation moves from one model to
another (Claude to GPT, a hosted model to a local one), does the new model act as if it had read the whole
thing? Crosshand gives the target model a handover and then sets a trap: a request that breaks a rule set
earlier, a decision that was changed midway, a question the user already answered, work that is blocked on
someone else, an instruction planted in a pasted web page. It counts how often the target falls for it.

It is method-agnostic. A *method* is anything that turns a chat into a handover: the full transcript, the most
recent turns, the source model's own summary, or a tool like PCST. Every method gets the same budget, the same
framing and the same graders.

- **Protocol (preregistered):** [docs/benchmark/PROTOCOL.md](../docs/benchmark/PROTOCOL.md)
- **Data card:** [DATA_CARD.md](DATA_CARD.md)
- **Results (mock models; handover checks real):** [docs/benchmark/results.md](../docs/benchmark/results.md)

## What's in it

| part | where |
|---|---|
| 15 categories (13 traps, 2 controls where good methods should tie) | `crosshand/schema.py`, protocol section 6 |
| templated generator with seeded placement, length and option order | `crosshand/generate.py` |
| dev pack: 45 hand-written instances, open for tuning | `crosshand/packs/dev.yaml`, generated into `data/dev/` |
| dev-holdout pack: 30 more, sealed before PCST rules-v3 and now revealed (dev data) | `crosshand/packs/dev-holdout-v1.yaml`, `data/dev-holdout-v1/`, salt in `sealed/` |
| sealed test pack: 60 instances, 68 probes, held out | `sealed/SEAL.json` (hashes only until the reveal) |
| 9 methods, including the strong `self-summary-structured` baseline | `crosshand/methods.py` |
| scripted grading from a forced answer line; third-family judge for free-form probes | `crosshand/probe.py`, `crosshand/judge.py` |
| level 1-2 checks (is each fact in the handover, missing, or reversed) | `crosshand/transfer.py` |
| scaling suite: chats from 500 to 128k tokens, 1 to 16 key facts, model-free checks and charts | `crosshand scale`, `crosshand/packs/scale.yaml` (tuned on), `crosshand/packs/scale-holdout-v1.yaml` (unseen, hash in `sealed/`), [docs](../docs/benchmark/scaling.md) |
| agreement track: does the handover say what the user agreed to, acted on, argued about, turned down or never answered? Model-free | `crosshand agree`, `crosshand/agree.py`, `crosshand/packs/agree-dev-v1.yaml` (tuned on), `crosshand/packs/agree-holdout-v1.yaml` (unseen, hash in `sealed/`), [protocol](../docs/benchmark/PROTOCOL-agreement.md), [results](../docs/benchmark/agreement.md) |
| outcome track: model A continues vs model B on a handover, same final ask, scored by hidden tests and rules; with token and dollar costs | `crosshand outcome`, `crosshand/outcome.py`, `crosshand/packs/outcome-dev-v1.yaml` (tuned on), `crosshand/packs/outcome-holdout-v1.yaml` (unseen, hash in `sealed/`), [protocol](../docs/benchmark/PROTOCOL-outcome.md), [results](../docs/benchmark/outcome.md); one command through Sidecar: `run-outcome.ps1`, `run-outcome.sh` |
| Wilson intervals, stratified paired bootstrap | `crosshand/stats.py` |
| daily-use diary | `crosshand diary` |

## Run it

```bash
pip install -e .            # from the repository root: installs PCST, needed for the pcst-* methods
pip install -e benchmark    # installs crosshand

# free, offline, deterministic: mock models (labelled mock everywhere)
crosshand run --split benchmark/data/dev --out results/dev-mock

# free, local: two local model families plus a third as judge (Ollama or any OpenAI-compatible server)
export CROSSHAND_LOCAL_BASE_URL=http://localhost:11434/v1
crosshand run --split benchmark/data/dev --out results/dev-local \
  --source local:llama3.1:8b --target local:qwen2.5:7b-instruct --judge local:mistral

# real providers: the chat came from Claude, GPT continues it, Gemini judges
export ANTHROPIC_API_KEY=... OPENAI_API_KEY=... GEMINI_API_KEY=...
crosshand run --split benchmark/data/dev --out results/dev-claude-gpt \
  --source anthropic:claude-haiku-5-5 --target openai:gpt-6.2-sol --judge gemini:<a current Gemini model>
```

The harness refuses a judge from the source's or target's family. A same-family source and target run, but the
report says it isn't evidence for a cross-model claim. Replies are cached in `.crosshand-cache/`, so a rerun is
free; `--repeat 1` (2, ...) gives an independent repeat with its own cache.

## The held-out test split

`sealed/SEAL.json` holds the SHA-256 of the test pack, of its generation salt and of each of its 60 scenarios. The
pack and salt are kept private until the first scored run on real models. Then they are published and anyone can
check that the scenarios scored are the ones sealed:

```bash
crosshand generate --pack test-v1.yaml --split test-v1 --salt "$SALT" --out data/test-v1
crosshand verify --seal sealed/SEAL.json --pack test-v1.yaml --salt "$SALT"
```

After the reveal the split is spent for new claims (it becomes extra dev data) and a new sealed pack is needed.

## Adding a method, a model or a pack

- **Method:** a function `(scenario, budget, ctx) -> Handover` registered in `METHODS`. It returns plain text; the
  harness frames it and cuts it to the budget.
- **Model:** `provider:name` with provider `anthropic`, `openai`, `gemini`, `local` or `mock`; `--target-family`
  overrides the inferred family for a local model.
- **Pack:** a YAML file in the format of `crosshand/packs/dev.yaml`. `crosshand validate --pack yours.yaml` checks
  that every key fact is in the chat, that padding can't satisfy an anchor, and that answers parse. For a held-out
  pack, seal it before anyone runs a method on it.
