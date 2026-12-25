---
hide:
  - navigation
---

<div class="hero" markdown>

# Carry a task between AI chats without losing the plot

<p class="lead">PCST saves the <em>working state</em> of a conversation (the goal, the rules you set, what you
already decided, what's blocked and on whom, what's done) and hands it to whichever model picks the work up next:
Claude, ChatGPT, Gemini or a model running on your own machine.</p>

[Get started in 5 minutes](getting-started.md){ .md-button .md-button--primary }
[How it works](how-it-works.md){ .md-button }

</div>

<video controls preload="metadata" poster="assets/pcst-demo.gif" style="width:100%;border-radius:8px">
  <source src="assets/pcst-demo.mp4" type="video/mp4">
  <img src="assets/pcst-demo.gif" alt="PCST demo">
</video>

<small>Two minutes, recorded from real runs of pcst by `scripts/video/demo_video.py`. The web UI frames are the
running page rendered without a browser.</small>

## The problem

You've spent an afternoon with one assistant working something out. Along the way you told it things that
matter: *never retry a card that came back as a hard decline*, *we already ruled out exponential backoff*,
*don't touch `next_attempt_at()` until the data team says whether we store timezones*.

Then you need to continue somewhere else. The context window filled up, a different model is better at the next
part, a colleague is taking over, or you just want to switch apps. Today you have three bad options:

- **Paste the transcript.** Long, expensive, and the rule you set in message 3 is buried under 40 messages.
  When the window runs out, apps drop the oldest turns first, which is exactly where the rules were.
- **Ask the model to summarize itself.** The model you're leaving becomes the only witness to what happened. It
  compresses away the exact limits and ruled-out options, can't see the early messages it already truncated,
  restates a changed decision in its old form, fills gaps with things nobody said, and repeats the API key you
  pasted. Each re-summary drifts further, and nothing in it points back to the conversation, so you can't check it.
- **Keep a markdown "memory" file.** Works until you forget to update it, it contradicts itself, and nobody
  knows which line is still true.

!!! quote ""
    **Depending on model A to tell model B what happened in model A's chat is fragile. PCST exists to remove
    that dependency.** It works from the chat app's own export, the record of what was actually said, and checks
    anything a model reports about itself against that record.
    [Why not just ask the model? :octicons-arrow-right-24:](why.md)

## The idea

Treat the conversation's state as **data**, extracted from the **record**, not from anyone's memory of it.
PCST reads the chat export and keeps a small, typed record:

```mermaid
flowchart LR
    A["Chat record<br/>ChatGPT · Claude · Gemini export<br/>or pasted text"] --> B["Extract<br/>typed items, linked to<br/>the messages they came from"]
    B --> C[("Task state<br/>goals · hard rules · decisions<br/>questions · progress · files")]
    C --> D["Govern<br/>scrub secrets · resolve conflicts<br/>enforce 'local only'"]
    D --> E["Plan<br/>hard rules first<br/>fit a token budget"]
    E --> F["Handoff<br/>for Claude · ChatGPT ·<br/>Gemini · local model"]
```

Each item knows **what kind of thing it is** (a hard rule is not a preference), **whether it's still true** (a
decision that was changed is marked superseded, so the next model doesn't see both), **how much it matters**
(hard rules and blockers are *protected* and are never dropped to save space) and **where it came from** (which
turn, which screenshot, how confident the extraction was, whether you confirmed it).

## What you get

<div class="grid cards" markdown>

-   :material-import: **Save any chat**

    ---

    Official exports from ChatGPT, Claude.ai and Google Takeout (Gemini), including images and attachments,
    or text copied straight from a chat page.

    [:octicons-arrow-right-24: Save a chat](guides/capture.md)

-   :material-content-copy: **One-command handoff**

    ---

    `pcst handoff billing --to claude --copy` and paste. Each target gets the format it reads best, sized to a
    token budget, with secrets removed.

    [:octicons-arrow-right-24: Continue in another model](guides/handoff.md)

-   :material-robot-outline: **Save and resume from your editor**

    ---

    Connect PCST to Claude Desktop, Claude Code, Cursor, VS Code or Windsurf. Say *"save this task to pcst"* in
    one and *"resume it"* in another. What the model saves is marked as its own account and checked against the
    export when you capture it.

    [:octicons-arrow-right-24: MCP setup](MCP.md)

-   :material-monitor-dashboard: **See and fix it**

    ---

    `pcst ui` opens a local page to browse tasks, correct what extraction got wrong, see where each item came
    from, and copy a handoff.

    [:octicons-arrow-right-24: The web UI](guides/web-ui.md)

-   :material-image-text: **Screenshots, voice notes, PDFs**

    ---

    A rule that only appears in a screenshot is still a hard rule. Media is read once, and the next model gets
    the original or the text, depending on what it can read.

    [:octicons-arrow-right-24: Multimodal](MULTIMODAL.md)

-   :material-shield-check-outline: **Safe by default**

    ---

    Everything stays on your machine in `~/.pcst`. Secrets are scrubbed before storage and before every handoff.
    A task marked local-only refuses hosted models.

    [:octicons-arrow-right-24: How it works](how-it-works.md#governance)

</div>

## What a handoff looks like

```text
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

About 300 tokens. The 15-turn chat it describes is about 1,200, and the gap grows as chats get longer.

## Does it work?

On an offline benchmark of 17 hand-written working sessions, with the carried context held to 512 tokens,
a handoff built from correct state kept **every** hard rule, blocker and decision, never brought back a
decision that had been changed, and never leaked a secret. Pasting recent turns kept about a third of the state
and leaked secrets. How well PCST does in practice depends on how well the state is extracted, which is why
saving through the model you're chatting with (MCP) is the recommended path.

[:octicons-arrow-right-24: Results, method and what hasn't been measured yet](results.md)

## Install

```bash
pipx install git+https://github.com/AK11105/portable-conversation-state-transfer
pcst init
pcst demo
```

Python 3.10 or newer. Works offline; an API key or a local Ollama model makes extraction better.
[Full quickstart](getting-started.md).
