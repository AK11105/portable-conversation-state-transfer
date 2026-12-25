# Why not just ask the model?

The obvious way to move a task from one chat to another is to ask the first model: *"Summarize this
conversation so I can continue it somewhere else."* It takes ten seconds, and it is the most fragile link in the
whole process. PCST exists because of that.

## A model is an unreliable witness to its own conversation

When you ask model A to summarize its chat, you get model A's account of the chat, not the chat. That account is
produced under the same limits that made you want to leave in the first place.

**It drops what matters most.** Summaries are written for the gist. The specifics a task depends on (the exact
limit, the error code that must never be retried, the option you already ruled out, the person a blocker is
waiting on) are the details a summary compresses first. A hard rule comes back as a preference, or not at all.

**It can't see the whole chat.** Long conversations are truncated or compacted inside the model's context. The
rules you set in the first messages are often exactly the part the model no longer has when you ask, so the
summary is missing them and gives no sign that it is.

**It rewrites history.** A decision changed at message 30 can come back in its message-5 form, or as both
versions side by side. An open question gets reported as settled. Work in progress gets reported as done.

**It invents.** Asked for structure, models fill gaps with plausible content: a decision nobody made, a
constraint that sounds right, a file that was only mentioned.

**It drifts.** Summarize, continue, summarize again: every pass is a lossy copy of a lossy copy, and the errors
compound. After a few hops nobody can say which line is still true.

**It is shaped by its provider.** What the model "remembers" depends on that app's memory feature, its context
policy and its willingness to report: system instructions, safety behaviour and the model's own tendency to be
agreeable all colour what ends up in the summary.

**It leaks.** The API key you pasted in message 12 is just more text to summarize, and it goes into the next chat
with everything else.

**You can't check it.** A summary has no references. There is no way to ask "where did this line come from?"
or "what did the summary leave out?" without rereading the whole conversation, which is the work you were trying
to avoid.

None of this is a defect of one model. It's what happens when the system being moved is also the only witness
to what it contained.

## What PCST does instead

### 1. Start from the record, not from the model's account

Every major chat app lets you download your conversations: ChatGPT, Claude.ai and Gemini (through Google
Takeout) all give you an export with the messages as they were sent, and ChatGPT's includes the images and files
you uploaded. That export is the **source record**. PCST reads it directly.

```bash
pcst capture chatgpt-export.zip --pick "billing"
```

No model is asked what happened. The messages are imported as they are, normalized into one format, and kept.

### 2. A pipeline you can repeat and inspect

```mermaid
flowchart LR
    E["Chat export<br/>(source record)"] --> I["Import<br/>every message, files, images"]
    I --> N["Normalize<br/>one event format, ids e0…eN"]
    N --> X["Extract<br/>typed items, each linked<br/>to the messages it came from"]
    X --> G["Govern<br/>scrub secrets, flag conflicts,<br/>enforce restrictions"]
    G --> V[("Versioned state<br/>every change kept")]
    V --> P["Plan<br/>protected items first,<br/>explicit report of what was cut"]
    P --> H["Handoff"]
```

- **Typed items.** A hard constraint, a preference, a settled decision, an open question and a finished step are
  different kinds of thing, stored differently and treated differently.
- **Provenance on everything.** Each item records which messages it came from, the sentence it was taken from,
  what extracted it, how confident that was, and whether you confirmed it. In `pcst ui`, click ⓘ on any item.
- **Supersession, not overwriting.** When a decision changes, the old version is marked superseded and linked to
  its replacement. The next model sees only the current one, and the history keeps both.
- **Protected items.** Hard constraints, blocking questions and blocked work are *protected*: no token budget can
  drop them. If they alone don't fit, the handoff goes over budget and says so.
- **Versions.** Every capture and every edit is a new, immutable version. `pcst diff` shows exactly what changed.
- **Governance.** Secrets are scrubbed before storage and before every handoff. A task marked "local only"
  refuses hosted models. Contradictory rules are flagged for you to settle, not silently resolved.

### 3. If a model does report on itself, check it against the record

Saving through MCP is convenient: in Claude Desktop or Cursor you say *"save this task to pcst"* and the model
writes the state. But that *is* the model's own account, so PCST treats it as one. Every item saved that way is
marked as a **self-report**, and when you later capture the chat's export into the same session, each item is
checked against the messages:

```text
$ pcst capture chatgpt-export.zip --pick invoice --session invoices
updated invoices v2: 1 goals, 2 constraints, 1 decisions, 1 progress, 1 artifacts
checked 3 items the model saved against the chat record: 1 found, 1 not found, 1 contradicted;
4 items added from the record (see pcst state)

## Hard constraints (must be followed)
- `c2` Card numbers can be included in the CSV export _(protected, the chat record says otherwise; check this)_
- `c3` It must never include card numbers. _(protected)_

## Settled decisions (do not reopen unless the user does)
- `d1` Write Parquet files to S3 _(not found in the chat record)_

## Progress
- `p1` Waiting on finance. _(protected, blocked)_
```

- **Found**: linked to the message that says it, and kept once in the record's version.
- **Not found**: kept, with lower confidence, and labelled *not found in the chat record* in the state and in
  every handoff, so the next model knows not to treat it as settled.
- **Contradicted**: the record says the opposite (*"never include card numbers"* against a reported *"card
  numbers can be included"*); labelled for you to settle.
- **Missed**: what the model left out but the record contains is extracted from the record and added.

Nothing is deleted on the model's word or on PCST's: you decide, in `pcst ui` or with `pcst edit`.
`pcst check SESSION` runs the same check again at any time.

### 4. Measure it

PCST's [benchmark](results.md) scores what the next model actually receives against hand-written ground truth:
was each hard rule kept, distorted or lost; did a changed decision come back in its old form; did a secret leak;
was a restriction enforced. It compares PCST with what people do today: pasting recent turns, pasting the first
and last turns, and extractive summaries.

Every handoff also produces a **degradation report**: which items were left out to fit the budget, whether
protected items forced an overflow, and how each file or image was delivered. Loss is reported, not hidden.

!!! info "What is and isn't measured yet"
    The offline benchmark uses extractive summaries as its summary baselines. A summary written by a model, the
    "just ask it" approach, needs a live model, so it lives in the behavioral benchmark (`pcst bench-behavior`),
    which is built but hasn't been run against real models yet. The [results page](results.md) separates what was
    measured from what wasn't.

## Where the model still helps

PCST doesn't avoid models: it uses them where they are strong and checks them where they are weak. Reading a
messy conversation and pulling out its rules and decisions is a job a good model does well, so with an API key or
Ollama, PCST's LLM extractor does exactly that, from the **export**, with secrets scrubbed first, every item
validated against a schema, and its output treated as extraction to inspect rather than as the record.
The difference from "summarize your chat" is that the input is the record, not the model's memory of it, and the
output is typed, linked to its sources, versioned and checkable.
