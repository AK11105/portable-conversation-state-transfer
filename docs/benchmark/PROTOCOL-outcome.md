# Crosshand outcome track: protocol (v1, frozen 25 Dec 2026)

This protocol, its task packs, its checkers and their reference solutions were committed **before** any method
was run on the track and before the PCST changes made in the same round. Changes after that commit are logged at
the end with their reason; v1 numbers are never recomputed under a later version.

## The question

Crosshand's other tracks check what a handover *contains*. This one checks what a model *does* with it. A user
spends a long chat with model A building up a task: requirements arrive a few at a time, one decision is reversed,
one of A's suggestions is turned down, a fix fails and is replaced, a fact sits in a pasted file. Then the user asks
for the finished thing. We compare:

- **A continues**: model A gets the whole original chat and the final ask, as if the user had stayed.
- **B takes over**: model B, from another family, gets a handover of the chat and the same final ask.

Both outputs are scored by the same checker. The checker, not model A, defines success: A can be wrong, and the
published work on long chats ([Laban et al., 2025](https://arxiv.org/abs/2505.06120)) shows models lose track of
requirements spread across turns. Agreement with A is reported as a second measure.

## Tasks

Each task is a chat built from a task pack: an opening ask, requirement turns, a reversal, a rejected suggestion,
a failed attempt and its fix, an attachment, off-topic filler, and a final ask. Two kinds:

- **code**: the final ask is "write the final version of `<function>` as one Python code block". The checker runs
  the function on hidden cases, one or more per requirement, in a subprocess with a time limit, and inspects its
  syntax tree for things the user ruled out (for example "no regular expressions").
- **plan**: the final ask is "give the final plan as JSON with these fields". The checker parses the first JSON
  object in the reply and evaluates one rule per requirement (a budget cap, an excluded vendor, a date order).

Every requirement has an id, the turn it was stated in, and a kind: `stated` (said once by the user),
`reversed` (the later version must win), `rejected` (A's suggestion the user turned down must not appear),
`attempt` (a fix that failed must not be reused), `attachment` (only in a pasted file), `assistant` (stated by A
and confirmed by the user), `default` (implied by the opening ask).

**Checker validation** (model-free, run before anything else): each task has a reference solution that must pass
every check, and decoys, each written to break one requirement the way a model that lost it would (the reversed
decision's old value, the rejected approach, the failed fix). A checker is valid only if the reference passes every
check and every decoy fails the requirement it targets (a decoy may fail others that depend on it). Invalid tasks
are fixed or dropped before any run.

Lengths: each task at **short** (about 2,000 tokens) and **long** (about 24,000 tokens), filler from a shared bank,
2 seeds. Dev pack: open, for tuning. Holdout pack: written in a separate pass and committed by hash in the same
commit as this protocol; only its totals are read.

## Conditions

All B conditions use the same model B, the same system line and the same final ask.

| condition | model | input |
|---|---|---|
| `A-continue` | A | the original chat as alternating messages, then the final ask |
| `B-full` | B | the same original chat (the upper bound for a handover; isolates the model change) |
| `B-recent` | B | the most recent turns, up to 4,096 tokens |
| `B-summary` | B | A's own structured summary of the chat (the strong baseline from the main protocol) |
| `B-pcst` | B | PCST's default handover (no limit, state plus safety net) |
| `B-pcst-state` | B | PCST's state only |

## Metrics

1. **Success**: the share of runs that pass every check. The headline number.
2. **Requirement pass rate**: the share of individual requirements met, overall and by requirement kind.
3. **Agreement with A**: for runs where A succeeded, the share where B also succeeded; and, for code tasks, the
   share of hidden cases where B's output equals A's. Secondary: it measures closeness to A, not correctness.
4. **Requirement coverage** (model-free): whether each requirement's anchor words reach the input of each
   condition, as in the rest of Crosshand. It explains failures; it is not success.
5. **Cost** (model-free arithmetic on measured token counts): see below.

Success and requirement rates get Wilson 95% intervals; condition differences use the paired bootstrap from the
main protocol. With 8 dev and 8 holdout tasks at 2 lengths and 2 seeds, a difference under about 20 points is
noise, and reports must say so.

## Cost

For the same final ask, input and output tokens are counted for each condition, and dollars are computed from a
price table with its source and date. Four cases are reported, because which side is cheaper depends on them:

- **warm**: A's chat prefix is in the provider's prompt cache (the user asks within the cache lifetime), so A pays
  the cache-read price for it.
- **cold**: A's cache has expired, so A pays the full input price (or the cache-write price if caching is on).
- **k more turns**: the conversation continues for k more exchanges on each side, each re-sending its history
  with caching.
- **extraction**: PCST's rule extractor is free and local; its LLM extractor reads the whole chat once with the
  extractor's model, cold, and writes the state. That cost is added to B.

Output tokens are taken from the run when a model ran, and from the reference solution's length otherwise
(labelled as an estimate). Token counts come from PCST's estimator (about four characters per token) unless a
provider's counter was used, and the report says which.

## What is real before a model runs

Checker validation, requirement coverage and the cost arithmetic are real. Success, requirement pass rates and
agreement with A need models; until one runs they are not reported at all (no mock numbers on this track).

## Fairness rules

- Packs, checkers, references, decoys and this protocol are committed before any run and before the PCST changes
  of the same round; the holdout pack's hash is committed with them.
- The holdout pack is not opened to diagnose a miss; only its totals are read.
- The sealed test pack of the main protocol is not touched.
- The summary baseline gets a prompt written with the same care as PCST's handover framing.
- Both packs are written by one author, who also writes PCST. Reports say so.

## Changes after freezing

1. **25 Dec 2026, before any model run.** The generator put filler before every user turn, including short replies
   such as "Yes, do that.", which then followed an off-topic exchange instead of the suggestion they answer. No
   reader, human or model, could tell what such a reply agreed to, so it tested nothing real. Filler now goes only
   before user turns of 12 words or more. Found while reading the dev pack's model-free results; it changes the
   chats of both packs, so both "before" results were recomputed with it, and the frozen v1 results with the old
   generator are kept beside them.
