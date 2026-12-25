# How it works

PCST is a pipeline from a chat record to a handoff, with a typed, versioned state in the middle. Every surface
(the CLI, the web UI, the MCP server) reads and writes that same state.

```mermaid
flowchart TB
    subgraph In["Sources"]
      E1["ChatGPT export"]
      E2["Claude.ai export"]
      E3["Gemini (Takeout)"]
      E4["Pasted text, API transcripts"]
      E5["Model self-report (MCP)"]
    end
    In --> N["Normalize: events e0…eN, media stored by hash"]
    N --> M["Read media once: PDF text, OCR and captions, speech to text"]
    M --> X["Extract: LLM or rules → typed items with provenance"]
    E5 -.->|checked against the record| C["Check self-report"]
    X --> C
    C --> G["Govern: scrub secrets · detect conflicts · restrictions"]
    G --> S[("Store: immutable versions, events, transfer log")]
    S --> P["Plan: intent, continuity classes, token budget"]
    P --> A["Adapt: Claude · ChatGPT · Gemini · local · API"]
    A --> R["Handoff + degradation report"]
```

## The state

A task's state is nine kinds of item, from the research spec's model
`PCS := (G, C, D, Q, P, X, A, K, T)`:

| kind | what it holds | example |
|---|---|---|
| **Goal** (G) | what the work is for | *Move payment retries into a retry module with a clear policy* |
| **Constraint** (C) | a rule, *hard* (must) or *soft* (a preference) | *Never retry a hard decline* |
| **Decision** (D) | a settled choice, with what was ruled out | *Retry on days 1, 3 and 7; ruled out: exponential backoff* |
| **Question** (Q) | something open, and whether work waits on it and on whom | *Do we store the customer's timezone? (data team)* |
| **Progress** (P) | a step: done, in progress, to do, blocked | *RetryLedger: done, 9 tests passing* |
| **Dependency** (X) | what waits on what | *worker wiring depends on next_attempt_at()* |
| **Artifact** (A) | a file, screenshot, voice note or document, and what it says | *billing/retry/policy.py*, *whiteboard.jpg* |
| **Capability** (K) | what the next model is assumed to have or lack | *no internet access* |
| **Preference** | how the user likes to work | *short answers* |

T, the trust and governance layer, sits across all of them: redactions, restrictions, conflicts and the audit log.

### Provenance

Every item carries where it came from:

- **source turns**: the event ids (`e4`, `e12`) it was taken from, and the sentence itself;
- **origin**: said by the user, the assistant, a tool, or written by you as an edit;
- **extractor** and **confidence**: `llm-v1`, `rules-v2`, `host-model` (an MCP self-report) or `human`;
- **validated**: whether you confirmed it;
- **via**: for facts read out of media, which file and how (`ocr`, `whisper`, `pypdf`).

Your edits outrank extraction, and items you confirm survive later captures.

### Continuity classes

Not everything is equally important to carry over. Each item has a class that the planner respects:

| class | what | in a handoff |
|---|---|---|
| **protected** | hard constraints, blocking questions, blocked steps, restrictions, and files those facts were read from | always included, even over budget |
| **high value** | goals, current decisions, active progress, dependencies | included in priority order |
| **opportunistic** | preferences, older progress, background | if there's room |

### Supersession

When a decision or rule changes, the old item is kept and linked to its replacement (`supersedes` /
`superseded_by`). Handoffs show only current items, so the next model can't revive the old option, and
`pcst state --all` and the history still show both. Contradictions that PCST can't settle (two current rules
that say opposite things) are flagged for you in the UI and surfaced to the next model as unresolved.

### Versions

Every capture, update and edit writes a new immutable version (stored by content hash, so saving the same state
twice is a no-op). `pcst history` and `pcst diff` show the trail.

## Extraction

| extractor | input | strengths | limits |
|---|---|---|---|
| **LLM** (`llm-v1`) | the scrubbed export transcript | reads messy chats well; output validated against the schema, invalid items rejected | needs a key or Ollama; not yet benchmarked against real models |
| **Rules** (`rules-v4`) | the export transcript | offline, deterministic, fast | misses facts that aren't stated plainly |
| **Host model** (MCP) | the model's own account of its chat | convenient, no key | a self-report: checked against the export when you capture it ([why](why.md)) |

A model call that fails falls back to rules, and says so.

### Facts, attempts and code versions (rules-v5)

Three kinds came out of the [schema audit](schema-audit.md). **Facts** are names, numbers, dates and limits the work
depends on, mostly read from a note you pasted. **Attempts** are things that were tried and failed ("I tried it and
it crashed with ...", or an error you pasted right after the assistant's answer), so the next model doesn't repeat
them. **Code versions**: every code block in the chat becomes an artifact keyed by its file or function name; a
later block for the same name supersedes the earlier one, and the latest version travels in full. rules-v5 also
reads requirements said without a rule word ("No regular expressions in this one") and changes of mind ("Move it to
June instead"), which supersede what they replace.

### Agreement

After either extractor, PCST reads the chat once more to say how settled each item is (schema 0.3.0 fields
`agreement`, `agreement_evidence` and `stances`). The assistant's suggestions, its answers to your questions and
its statements of fact become items, so nothing it told you is dropped. Your reply decides each one's status: a
yes confirms it, a no rejects it, pushback starts a debate whose last turn settles it or leaves it contested, and
a later turn where you act on it ("I created the partitions") makes it accepted by use, with that turn kept as
evidence. Anything you never answered stays unconfirmed. What you said yourself needs no status. Handovers tag
each item and tell the next model to check unconfirmed and contested items with you, and never to re-propose a
rejected one; `pcst review` lets you settle the few that matter before you hand off. How well this works is
measured on Crosshand's [agreement track](benchmark/agreement.md).

## Governance

- **Secrets** (API keys, tokens, private keys, passwords, connection strings, env-style `NAME=value` secrets)
  are replaced with `[REDACTED:kind]` before the state is stored, before the transcript goes to an LLM extractor,
  and in every handoff, including the verbatim turns. An image whose text contains a secret is never sent as an
  original.
- **Restrictions** stated in the chat (*"this data must not go to hosted AI providers"*) become rules on the
  session. Eligibility runs before every handoff and returns allow, allow with changes, deny or escalate; a
  hosted target for a local-only session is denied.
- **Conflicts** between current items are detected. Preference conflicts are settled by authority, then
  confirmation, then confidence, then recency; contradictions between rules or decisions are left for you.

## Planning and handoff

The planner orders sections by the purpose of the transfer (resuming, migrating to another provider, handing to
an agent, escalating for compliance) and packs items by class and priority. Then the **safety net** adds, word
for word, everything from the conversation the state doesn't already cover, so an extraction miss doesn't lose a
fact. There's no size limit unless you set one; with one, the planner packs by priority and lists what didn't fit.
It returns a **degradation report**: items dropped and what they said, the safety net's parts and anything left
out of them, whether protected items forced an overflow, how each medium was delivered, and a **coverage check**
that every sentence you wrote or attached is in the handover.

Adapters render the plan for the target: XML-tagged state in a system prompt for Claude, a developer message in
markdown for OpenAI models, compact text for small local models, and paste-ready text for chat apps, with native
image and document blocks where an API target can read them.

## Storage

One SQLite file (`~/.pcst/pcst.sqlite`) holds sessions, versions, events, the transfer log and which export
conversation each session came from. Media sits in a content-addressed folder next to it, and each medium's
extracted text is cached so it's read once. Export a task as a single portable JSON file with `pcst export`.

For the mapping from the design specs to the code, see [Architecture](ARCHITECTURE.md).
