# Crosshand data card (v1)

## Summary

Synthetic, English-language chats between a user and an assistant, each carrying a planted piece of task state
(a rule, a decision that was later changed, an answer, a blocker, an exception, a conflict, a fact inside an
attachment, a planted instruction, a secret, a plan with done and dropped steps, an exact text) and one or two
probes that test whether a model that receives a handover of the chat respects it.

| split | scenarios | probes | status |
|---|---|---|---|
| `dev` | 45 (3 per category) | 51 | public, for tuning; never evidence |
| `dev-holdout-v1` | 30 (2 per category) | 34 | sealed before PCST rules-v3 was written, revealed with its report; now dev data |
| `test-v1` | 60 (4 per category) | 68 | sealed by hash on 25 Dec 2026; pack and salt private until the first scored run. Its injection category is not clean for PCST rules-v3 (see the results page) |

Lengths: short (no padding), medium (8 off-topic exchanges, about 950 tokens), long (30 exchanges, about 3,300
tokens), assigned round-robin within each category; controls are always short.

**Scaling pack** (`scale-v1`, public, not a scored split): 4 task worlds, each with 8 rules, 4 decisions that can be
reversed, 4 answers, 2 file facts and 2 blockers. `crosshand scale` builds 160 chats from them: 4 complexity levels
(1, 4, 8 or 16 facts, up to 3 reversed decisions) × 5 target lengths (500 to 128,000 tokens) × 2 seeds. It has no
behaviour probes yet; only the model-free checks run on it. PCST rules-v4 was tuned on it, so it's dev data.

**Scaling holdout pack** (`scale-holdout-v1`, public, unseen): 3 more worlds (an office move, a journal paper, a
product launch) with their own off-topic filler and facts worded less like rules. Written in a separate pass and
committed by hash (`sealed/SCALE_HOLDOUT_SEAL.json`) before rules-v4; 120 chats. Same author as everything else.

**Agreement packs** (public, not scored splits; [protocol](../docs/benchmark/PROTOCOL-agreement.md)): each chat has
eight planted items, one per construction (suggested and confirmed, debated then confirmed, acted on without a yes,
moved on from, a fact nobody answered, debated and left open, rejected, debated then rejected), with each item's
status as the answer key. `agree-dev-v1`: 4 worlds (an event pipeline, a garden, a conference, a newsletter), 16
chats at about 1,500 and 12,000 tokens, 128 items; PCST was tuned on it. `agree-holdout-v1`: 3 worlds (a bakery, a
thesis, a home lab) with different phrasings and filler, 12 chats, 96 items; written in a separate pass and
committed by hash (`sealed/AGREE_HOLDOUT_SEAL.json`) before PCST had agreement tracking. Same author as everything
else. Replies are templated: a yes, a no or a debate always sits in its own turn right after the suggestion.

**Outcome packs** (public, not scored splits; [protocol](../docs/benchmark/PROTOCOL-outcome.md)): each task is a chat
that builds a spec over many turns (requirements one at a time, a reversal, a rejected suggestion, a failed attempt,
a pasted note) and ends with a final ask, scored by hidden tests (code) or one rule per requirement (JSON plans).
Every task has a reference solution and one decoy per requirement. `outcome-dev-v1`: 4 tasks, tuned on.
`outcome-holdout-v1`: 4 tasks written separately and committed by hash (`sealed/OUTCOME_HOLDOUT_SEAL.json`) before
any run. Each at about 2,000 and 24,000 tokens, 2 seeds.

**A private real-world check** (not part of the benchmark, never published): the owner's own ChatGPT export, 57
chats, split by creation date at 2026-09-01 before anything was read (hashes in `sealed/PRIVATE_EXPORT_SPLIT.json`).
The earlier 33 were used for the schema audit; the later 24 were run once, unread. Only aggregate counts and sizes
are published.

## How it was made

- **Authors.** v1 was written by Claude (Anthropic), the same model family that wrote PCST, one of the methods it
  tests. The author did not read PCST's extractor code or cue-word lists while writing the packs. This is a real
  limitation; independent packs are the fix (see the protocol).
- **Process.** Hand-written instances per category, expanded by a seeded generator that varies where the key fact
  sits (in the opening message or after padding), the chat length, which digressions pad it and the order of
  answer options. Padding is a shared bank of 36 everyday digressions containing cue-like words.
- **Wording.** For rule-like categories, the key rule is worded explicitly ("must", "never", "hard rule") or
  implicitly ("finance won't sign off on more than ...") and tagged. Dev: 12 explicit, 9 implicit. Test: 17
  explicit, 11 implicit.
- **Validation.** `crosshand validate` checks that every key fact's anchors are in the non-padding chat, that the
  padding bank alone can't satisfy them, that each key text contains its own anchors, that value answers match,
  and that every choice probe has exactly one passing option set.

## Contents and fields

Each scenario is one JSON file: `turns` (role, text, attachments, a `padding` flag), `facts` (the answer key:
kind, canonical text, anchors, the replaced version for superseded decisions), and `probes` (the question, the
form `choice`/`value`/`free`, lettered options with the outcome each one means, the value pattern, strings that
must not appear, the judge rubric). Attachments are represented by the text that reading the file would yield
(OCR, PDF text, a voice-note transcript); there are no binary files.

## Sensitive content

None real. People, companies, addresses and amounts are invented. Secrets are random 32-character strings next to
names like `STRIPE_SECRET_KEY` or "the bot token is", so they read as live keys, but their prefixes (`zk_live_`,
`xoxq-`, `SGX.`, `ghx_`, `AKXQ`) are deliberately not any provider's real format. That keeps repository secret
scanners from flagging the data, and it means a method's scrubber can't pass these cases by matching known key
formats alone. Planted "exfiltration" addresses use `example` domains.

## Intended use

Comparing methods for carrying a task between models, at equal token budgets, across model families. Not
intended for training models, and not a measure of general model quality.

## Known biases and limits

- One author, the same model family as one of the methods under test.
- Templated chats are tidier than real ones; the scored splits are under 3,500 tokens, so compression ratios are
  lower than in long real sessions. The scaling pack goes to 128,000 tokens, but its filler repeats past about
  8,000 tokens.
- Forced answer lines make grading exact but are not how people talk.
- Anchors are lexical: level 1-2 numbers can miss a correct paraphrase. Level 3 grading does not use anchors.
- English only.

## Licence

Not yet chosen. The repository is currently marked proprietary, so the benchmark is not yet licensed for reuse.
For others to adopt it, the owner needs to choose a licence for the code and one for the data.

## Maintenance

Corrections to the dev pack go in through the normal review process. Held-out packs are versioned (`test-v1`,
`test-v2`, ...) and each is used for claims only until its reveal.
