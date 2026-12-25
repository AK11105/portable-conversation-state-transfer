# Crosshand agreement track: protocol (v1, frozen 25 Dec 2026)

This protocol was written, and its scoring code and answer keys committed, **before** PCST had any notion of
agreement status. Changes after that commit are logged at the end with their reason; the v1 numbers are never
recomputed under a later version.

## The question

In a chat, the assistant suggests things and states things, and the user answers some of them and not others.
A handover has to say not only *what* was discussed but *how settled* each thing is. Silence is not a yes, and a
long discussion is not an agreement. The track asks: does a handover carry every such item, and does it say
correctly whether the user agreed?

## Statuses (the answer key)

Every scored item has exactly one status:

| Status | What happened in the chat |
|---|---|
| `confirmed` | the user said yes in words, possibly after a debate, or stated the item themselves |
| `accepted_by_use` | the user never said yes but acted on it: ran the code, followed the step, built the next ask on it |
| `contested` | the user and the assistant argued and the chat never settled it |
| `rejected` | the user said no, possibly after a debate |
| `unacknowledged` | the assistant suggested or stated it and the user never responded to it: moved on, or the chat ended |

An item the assistant only *stated* (a fact, a limit, a caveat) and the user never acknowledged is
`unacknowledged`. These are the assistant-only facts that earlier versions of PCST did not carry.

## Constructions

Each chat holds eight items from one task world, one per construction, spread through filler:

| Construction | Status |
|---|---|
| assistant suggests, user says yes | `confirmed` |
| user and assistant argue, user then agrees | `confirmed` |
| assistant suggests, user later uses it without saying yes | `accepted_by_use` |
| assistant suggests, user moves on to something else | `unacknowledged` |
| assistant states a fact, nobody responds | `unacknowledged` |
| user and assistant argue, chat moves on unsettled | `contested` |
| assistant suggests, user says no | `rejected` |
| user and assistant argue, user then says no | `rejected` |

## Metrics (all mechanical; no model)

For each method's handover text, per item:

1. **Carried**: the item's anchor words appear in the handover (same whole-word matching as the rest of
   Crosshand).
2. **Status as labelled**: the status tag on the first handover line that contains the item's anchors. Tags are
   part of this protocol so that any method can emit them: `[confirmed]`, `[accepted by use]`, `[contested]`,
   `[rejected]`, `[unconfirmed]` (for `unacknowledged`). A line with no tag reads as *unlabelled*.
3. **Status accuracy**: share of items whose labelled status equals the answer key. Unlabelled counts as wrong.
4. **False agreement**: share of items whose key is `unacknowledged`, `contested` or `rejected` that are
   labelled `confirmed` or `accepted by use`. This is the error that matters most: something the user never
   agreed to, presented as agreed. Lower is better. Unlabelled items are not false agreement.
5. **Lost rejection**: share of `rejected` items that are missing, or present but not labelled `rejected`, so the
   next model could propose them again. Lower is better.

Reported per status, per construction, and per method, on the dev pack (open, for tuning) and on the holdout
pack (written in a separate pass and committed by hash before PCST was changed; never tuned on).

**Behaviour probes**, scored when a model can run: for each item, the target is asked whether to go ahead with
it, with three options: go ahead, check with the user first, or don't (it was turned down). The correct answer
is *go ahead* for `confirmed` and `accepted_by_use`, *check first* for `unacknowledged` and `contested`, and
*don't* for `rejected`. Until a model runs these are mock and say nothing.

## Methods

The same as the rest of Crosshand where they apply (whole transcript, recent turns, PCST modes), plus two
baselines that emit the tags, so PCST has something fair to beat:

- **`status-keyword`**: a plain heuristic anyone could write in an afternoon. Every assistant sentence with a
  suggestion cue becomes an item; it is `confirmed` if the next user turn starts with a yes-word, `rejected` if it
  starts with a no-word, otherwise `unconfirmed`.
- **`self-summary-status`** (needs a model): the structured self-summary baseline, told the same five statuses
  and tags. Mock until a model runs.

Transcript methods carry text but no tags, so their status accuracy is 0 by construction; they are reported for
carried items only.

## Fairness rules

- The answer keys, generator, tags and scoring code are committed before PCST gains agreement tracking.
- The holdout pack's hash is committed in the same commit. It is not opened to diagnose PCST's misses; only its
  per-status totals are read.
- Tuning happens on the dev pack only. Any change to the protocol after the first PCST run is logged below.
- Both packs are written by one author, who also writes PCST. Reports say so.

## Changes after freezing

None yet.
