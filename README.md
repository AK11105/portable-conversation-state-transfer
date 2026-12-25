# PCST: carry a task between AI chats without losing the plot

Move a piece of work from ChatGPT to Claude, from Claude to Gemini, or to a local model, and have the next model
know what the last one knew: the goal, the rules you set, what you already decided (and ruled out), what's blocked
and on whom, what's done. No pile of markdown "memory" files, no pasting a 40-message transcript.

Asking the model you're leaving to summarize its own chat is the fragile part: it drops exact limits and
ruled-out options, can't see what it already truncated, restates changed decisions in their old form, invents,
and repeats your secrets, with nothing to check it against. PCST works from the chat app's **export**, the record
of what was actually said, and keeps the task's **working state** as typed, versioned items, each linked to the
messages it came from. Anything a model reports about its own chat is checked against that record. Then it writes
a short handoff for whichever model picks the work up next. Hard rules are never dropped to save space, secrets are scrubbed,
and a chat marked "local only" can't be handed to a hosted model.

![PCST demo: capture a ChatGPT export with a PDF, fix the state, hand off to Claude, MCP and the web UI](docs/assets/pcst-demo.gif)

[Watch the 2-minute demo with captions (MP4)](docs/assets/pcst-demo.mp4). It was recorded from real runs by
`scripts/video/demo_video.py`, with no mocked-up screens; the web UI frames are the running page rendered without a browser.

## Five minutes

```bash
pipx install git+https://github.com/AK11105/portable-conversation-state-transfer   # or: pip install -e ".[media]"
pcst init        # finds an API key or Ollama if you have one; works offline without either
pcst demo        # loads two sample chats and prints a handoff, so you can see the shape of it
pcst ui          # opens a local page to browse, edit and copy handoffs
```

Then with your own chats:

```bash
# 1. save a chat
pcst capture ~/Downloads/chatgpt-export.zip --list          # what's in the export
pcst capture ~/Downloads/chatgpt-export.zip --pick 3         # or --pick "billing", or --all
pcst capture claude-export/                                  # Claude.ai export (folder or zip)
pcst capture takeout.zip                                     # Google Takeout, Gemini Apps activity
pbpaste | pcst capture - --session pricing                   # a chat page you selected and copied

# 2. continue somewhere else
pcst handoff pricing --to claude --copy      # paste it as the first message of a new chat
pcst handoff pricing --to chatgpt --copy
pcst handoff pricing --to local --out handoff.txt

# 3. keep it current
pcst capture ~/Downloads/chatgpt-export.zip --pick 3         # same chat again: only new turns are read
pcst edit pricing add constraint "Prices must stay in INR"   # or fix things in `pcst ui`
pcst state pricing                                           # what PCST thinks the task is
```

Capturing the same conversation again updates its session instead of making a new one.

## Save and resume from your editor (MCP)

```bash
pcst connect claude-desktop --write    # or: claude-code, cursor, vscode, windsurf (without --write it only prints)
```

Restart the app, then say *"save this task to pcst as pricing"*. Later, in any connected app: *"resume pricing
from pcst"*. What the model saves this way is its own account, so PCST marks it as a self-report; capture the
app's export into the same session and every item is checked against the record (found, not found, or
contradicted), and what the model left out is added. Snippets for each app: [docs/MCP.md](docs/MCP.md).

## Getting good extraction

| source of the state | quality | needs |
|---|---|---|
| Chat export, read by the LLM extractor | good, and checkable: every item links to its messages | `ANTHROPIC_API_KEY`, `OPENAI_API_KEY`, or Ollama running |
| Chat export, read by the rule extractor | fine on chats that state things plainly, misses a lot on others | nothing |
| The host model's own account, through MCP | convenient, as good as that model's memory of its chat | nothing; checked when you capture the export |

`pcst init` picks the best extractor you have, and capture falls back to rules if a model call fails. Whatever it
gets wrong, fix in `pcst ui` or with `pcst edit`: your edits are marked as confirmed and win over extraction.

## What a handoff looks like

A handoff from clean state (`pcst handoff billing-retries --to chatgpt --fill off`):

```
I'm continuing a task from another AI session. Below is its state, extracted with PCST. Treat it as
authoritative: follow every hard constraint, don't reopen settled decisions or suggest options marked as
ruled out, and don't start work that waits on an open question; tell me what it's waiting on instead.

# Task: Billing retry refactor
## Goals
- Move payment retries out of the cron job into billing/retry/policy.py with a clear policy
## Hard constraints (must be followed)
- Never retry a hard decline (do_not_honor, stolen_card, lost_card, closed_account)
## Progress
- [BLOCKED] next_attempt_at()
- [to do] Wire the module into the worker
- [done] RetryLedger, 9 tests passing
- [done] classify()
## Open questions and blockers
- Do we store the customer's timezone? (blocking; waiting on data team)
## Settled decisions (do not reopen unless the user does)
- Retry on day 1, 3 and 7 at 10:00 in the customer's local timezone, at most 4 attempts. Ruled out: exponential backoff.
## Preferences (follow unless I say otherwise)
- Keep answers short; bullet points are fine

First reply with two lines: where the task stands, and what you'd do next. Then wait for my go-ahead.
```

With the default `--fill on`, everything from the conversation the state doesn't already cover follows it, word
for word and with secrets scrubbed, so no fact is lost. There's no size limit unless you set one with `-b`; then
what didn't fit is listed at the end. The rule extractor's version of the same chat (`pcst demo`) is wordier and
noisier, which is why an LLM reading the export is the better way to capture.

Each target gets its own format: XML for Claude, markdown for ChatGPT and Gemini, compact text for small local
models. Files and screenshots from the chat travel as their extracted text; `--media-dir` exports the originals
for you to attach.

## Images, voice notes, PDFs

Screenshots, whiteboard photos, voice notes and PDFs are stored once by hash, turned into text once, and mined
for state like any other turn. A rule that only appears in a screenshot is still a hard constraint, with a note
saying which image it came from. PDF text works offline (`pypdf`); images and audio need a vision or speech model.
Details: [docs/MULTIMODAL.md](docs/MULTIMODAL.md).

## Does it work? (offline benchmark, held-out chats)

Long sessions, 512-token budget, scenarios the extractor never saw during development:

| strategy | fidelity | hard rules kept | secrets leaked |
|---|---|---|---|
| paste the most recent turns | 0.33 | 50% | yes |
| paste the first turn + recent | 0.70 | 89% | yes |
| extractive summary | 0.49 | 50% | yes |
| PCST, rule extractor | 0.51 | 78% | no |
| PCST, rule extractor + recent turns | **0.77** | 89% | no |
| PCST, correct state (the ceiling a good extractor aims for) | **1.00** | 100% | no |

With correct state, a handoff keeps every hard rule in about 400 tokens where a transcript needs four times
that and still leaks secrets. The rule extractor is the weak link, which is why LLM extraction from the export is the
recommended path. Method and limits: [docs/EVALUATION.md](docs/EVALUATION.md).

### Crosshand: the cross-model test

That benchmark checks what the next model *receives*. [Crosshand](benchmark/README.md) checks what it *does*: a model
from another family gets the handover and a trap (a forbidden option, a reversed decision, an answered question, an
injected instruction), at equal budgets for every method, with a [preregistered protocol](docs/benchmark/PROTOCOL.md)
and a test split sealed by hash before PCST ran on it. Its runs so far use mock models, so only its mechanical numbers
are real: after the rules-v3 fixes PCST's rule mode keeps 91% of key facts on dev (37% before) and 81% on a holdout
written before the fixes (23% before), with no planted secret or injected address in any handover
([results](docs/benchmark/results.md)). Across chats from 500 to 128,000 tokens, recent turns keep about half the key
facts at 2,000 tokens and none at 128,000. PCST's default handover, which has no size limit and carries word for word
whatever its extracted state misses, keeps every key fact at every length, also on chats it was never tuned on, for
about half the tokens of a long transcript ([scaling](docs/benchmark/scaling.md), [similar benchmarks](docs/benchmark/related.md)).
Its agreement track checks whether a handover says what you agreed to: each item is tagged confirmed, accepted by
use, contested, rejected or unconfirmed, and the next model is told to check the unconfirmed ones with you. On chats
PCST was never tuned on it labels 95% of items correctly (0% before), carries every item, including facts only the
assistant stated, and presents nothing as agreed that you didn't agree to ([agreement](docs/benchmark/agreement.md)).
An outcome track compares model A continuing the chat with model B taking over, scored by hidden tests rather than
by A, with the cost of each ([model A vs model B](docs/benchmark/outcome.md)); its success rates wait on a model
run. What the schema can and can't hold is in the [schema audit](docs/schema-audit.md), and the benchmark's weak
spots are in a [critique](docs/benchmark/critique.md).

## Commands

| command | does |
|---|---|
| `pcst init` | detect keys and Ollama, write `~/.pcst/config.json` |
| `pcst capture FILE\|DIR\|-` | save a chat (`--list`, `--pick`, `--all`, `--session`, `--replace`) |
| `pcst list` / `pcst state S` / `pcst search WORDS` | see what's saved |
| `pcst check S` | check what a model saved over MCP against the session's chat record |
| `pcst edit S add\|set\|confirm\|rm ...` | fix the state by hand |
| `pcst handoff S --to claude\|chatgpt\|gemini\|local\|generic` | `--copy`, `--out`, `-b TOKENS`, `--fill off`, `--media-dir`, `--review` |
| `pcst review S` | confirm or reject the few items that were never settled before you hand off |
| `pcst ui` | local web page on http://localhost:8765 |
| `pcst mcp` / `pcst connect APP` | MCP server, and its config for each app |
| `pcst export S` / `pcst import FILE` | one portable JSON file per task |
| `pcst diff S 1 2` / `pcst history S` | what changed between versions |
| `pcst render` / `pcst send` | API request bodies, or send to a provider directly (needs a key) |
| `pcst bench`, `bench-multimodal`, `bench-behavior` | the benchmarks |

Everything lives in `~/.pcst` (set `PCST_HOME` to move it). The web UI listens on localhost only and needs a
per-launch token, so other sites in your browser can't read it.

| variable | for |
|---|---|
| `ANTHROPIC_API_KEY` | LLM extraction, image and PDF reading, `send` |
| `OPENAI_API_KEY`, `OPENAI_BASE_URL` | the same with OpenAI; speech-to-text |
| `PCST_LOCAL_BASE_URL` (default `http://localhost:11434/v1`) | Ollama, vLLM, llama.cpp |
| `PCST_HOME` | where sessions and config live |
| `PCST_DEBUG=1` | full tracebacks instead of one-line errors |

## Honest limits

- Rule extraction misses things on chats that don't state rules and decisions plainly. Use an LLM extractor.
- Checking a model's self-report against the export matches words and negation, so a paraphrase can show as
  "not found". It labels items for you; it never deletes them.
- The LLM extractor, vision and speech paths are tested against mocks; they haven't been benchmarked against real
  models yet, and neither has the behavioral benchmark (`pcst bench-behavior`) that checks what the next model does.
- The importers follow the documented shapes of the ChatGPT, Claude.ai and Google Takeout exports. Export formats
  change without notice; if yours doesn't load, `pcst capture -` with the chat copied from the page always works.
  Gemini Takeout has no conversation boundaries, so turns are grouped by a 30-minute gap.
- `--copy` uses your system clipboard tool (pbcopy, wl-copy, xclip, xsel or clip); without one, use `--out`.

## Develop

```bash
python -m venv .venv && . .venv/bin/activate && pip install -e ".[dev]"
pytest -q && pcst bench && pcst bench-multimodal
python scripts/video/demo_video.py      # re-record the demo (needs ffmpeg, node + jsdom, weasyprint, pdftoppm)
```

Docs site: https://ak11105.github.io/portable-conversation-state-transfer/ (once GitHub Pages is turned on). It is
built with [Zensical](https://zensical.org) from `mkdocs.yml`: `pip install -r requirements-docs.txt && zensical serve`.
In the repo: [WHY](docs/why.md), [ARCHITECTURE](docs/ARCHITECTURE.md) (how the specs map to code), [EVALUATION](docs/EVALUATION.md),
[MULTIMODAL](docs/MULTIMODAL.md), [MCP](docs/MCP.md).
