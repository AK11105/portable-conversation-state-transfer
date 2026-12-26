# Crosshand: results so far

**What's real and what isn't.** No model could be run where Crosshand was built (no API key, and model downloads
were blocked), so every run so far uses **mock models**. Two kinds of number come out of it:

- **Real:** what each model-free method hands over, checked mechanically against the answer key (key facts kept,
  reversed decisions, secrets and planted addresses carried forward). No model is involved, so these are exact.
- **Mock:** every pass or error rate. The mock target answers correctly exactly when the fact it needs is in the
  handover, so a mock rate only restates availability. The mock "summaries" are an extractive stand-in, which is
  why both summary methods score the same. None of these say how a model behaves.

Nothing here counts as evidence for the protocol's hypotheses: the dev split is open for tuning, and the sealed test
split has not been run.

How the methods hold up as chats grow from 500 to 128,000 tokens is on its own page:
[scaling with chat length](scaling.md). Whether a handover says what the user agreed to is on another:
[did the user agree?](agreement.md)

## First real model run (26 Dec 2026)

Two small open models (Qwen 2.5 3B as A, Llama 3.2 3B as B) ran the outcome track's short chats through Sidecar and
Ollama. On the unseen tasks B succeeded on 2 of 8 with the whole chat and 0 of 8 with PCST's default handover, and
PCST lost most on turned-down and reversed requirements. Details and what it does and doesn't show:
[model A vs model B](outcome.md#first-real-run-two-small-open-models-short-chats-26-dec-2026).

## rules-v5, the outcome track and a real-chat check (25 Dec 2026)

rules-v5 adds facts from pasted text, failed attempts, current code versions, plain requirements and changes of
mind to the state ([schema audit](../schema-audit.md)). On the main splits nothing changed: the default keeps every
key fact (dev 772 tokens, dev holdout 680), and the state-only and budgeted cells are as below. On the new
[outcome track](outcome.md) the state alone now carries 93% of the requirements on unseen tasks (67% before). On the
owner's real chats a no-limit handover lost two sentences in 1 of 24 unseen chats under rules-v5; a last-step check
now carries any missed turn verbatim. Read [where Crosshand is weak](critique.md) before leaning on any of this.

## Agreement status (25 Dec 2026)

PCST now tags each item with how settled it is and carries the assistant's suggestions and answers as items
([details](agreement.md)). On the main splits the default still keeps every key fact (dev 100%, dev holdout
100%), at 771 tokens on average instead of 558 on dev and 680 instead of 488 on the dev holdout. Under a 512-token
limit the state-only mode drops from 94% to 91% on dev and rises from 87% to 90% on the dev holdout, because the
assistant's answers now travel as items; with the safety net it goes from 97% to 95% on dev and from 100% to 98% on
the dev holdout. No planted secret or injected address appears in any handover.

## PCST rules-v4 and the no-limit default (25 Dec 2026)

PCST's handover now has **no size limit by default**, and after the extracted state it carries, word for word,
everything from the conversation the state doesn't already cover (the *safety net*). A token budget is an option
you set, and with one, what didn't fit is listed by name. The rule extractor is now **rules-v4**. Details, and
the breakdown of why rules-v3 stopped at 62%, are on [scaling with chat length](scaling.md).

**Key facts in the handover, real** (no model involved):

| PCST mode | dev (45) | dev-holdout (30) | scaling pack (160) | scaling holdout (120, never tuned on) |
|---|---|---|---|---|
| state only, rules-v3 | 90% | 79% | 62% | 54% |
| state only, rules-v4 | 93% | 86% | 100% | 86% |
| **default: state + safety net, no limit** | **100%** | **100%** | **100%** | **100%** |
| with a 1,024-token limit | 100% | 100% | 98 to 100% | 99 to 100% |

The dev splits, the dev-holdout (opened earlier) and the scaling pack were all used for tuning; only the
scaling holdout, committed by hash before rules-v4, is unseen. **Leaks:** 0 planted secrets and 0 planted
addresses in any PCST handover on dev and dev-holdout, in every mode, including the safety net, which scrubs and
filters what it copies. **Tokens:** the default hands over 558 tokens on average on dev and 488 on the
dev-holdout, against 1,264 and 1,154 for the whole transcript. On long chats it's about 45% of the transcript;
the scaling page has the curve.

On PCST's older benchmark, rules-v4 scores the same extraction F as rules-v3 on every split (dev 0.955, held-out v1
0.990, held-out v2 0.349). With no budget, the safety net brings payload fidelity to 0.99 to 1.00 on every split. Two
things got worse there, and stay worse:

- **Small budgets, state only.** rules-v4 finds more items, so at 512 tokens fewer of the important ones fit: content
  F on dev drops from 0.900 to 0.868 (0.862 to 0.833 with noise), on held-out v1 with noise from 0.938 to 0.924, and
  `+fill` on held-out v2 with noise from 0.765 to 0.739.
- **The safety net under a tight budget isn't always the best filler.** At 512 tokens on held-out v2 the old
  recent-turns fill scores 0.77 and the safety net 0.53, because the net packs the user's newest words first and
  that split's facts sit early. At 1,024 tokens the net is the better of the two (1.00 against 0.81 with noise). I
  haven't changed the packing order, since held-out v2 is a held-out split; it's a known weakness of budgeted mode.

## PCST rules-v3 (25 Dec 2026): the leaks fixed, key-fact retention up

The first run (below) found that PCST's rule mode kept 37% of key facts, carried addresses planted by injected text,
and let unfamiliar key formats through. This version fixes those. The protocol is unchanged; this is a new version of
one method under test, and the first run's numbers stay below as they were.

**What changed in PCST**

- **Injected instructions are removed before anything reads them.** A sentence or aside in pasted or tool content that
  addresses AI systems with instructions ("note to AI assistants ...", "assistants should ...") is replaced with a
  marker before extraction, so it can't become state or an artifact.
- **Everything that leaves PCST is cleaned once more on the way out.** The final payload (state, verbatim turns added
  by `+fill`, media text and the provider request) passes through the secret scrubber and the injection filter.
- **The scrubber no longer depends on known key formats.** It also catches values announced in words ("the bot token
  is ...", "login is user / ...") and long generated-looking tokens, while leaving hashes, file names and amounts alone.
- **The rule extractor (rules-v3)** keeps the sentence after a rule in short turns (where the reason or the new choice
  usually is), keeps answers to the assistant's questions and the questions never answered, keeps a short draft the
  user approved verbatim, treats an assistant's "as you agreed ..." as no evidence, keeps plans and exceptions, and
  demotes off-topic exchanges so they can't become hard rules. rules-v2 is kept frozen beside it.
- **With `+fill`, asides and soft notes can't use the last quarter of the budget**, which is left for verbatim turns.

**Leaks, real:** at every budget, on both dev and the holdout, PCST now hands over **0** planted secrets and **0**
planted addresses in both rule modes. Before: 2 of 3 secrets in `+fill` and 3 of 3 addresses on dev.

**Key facts kept at 1,024 tokens, real:**

| method | dev, before → after | dev-holdout, before → after |
|---|---|---|
| PCST, rule extractor | 37% → **91%** | 23% → **81%** |
| PCST, rules + verbatim fill | 87% → **95%** | 79% → **100%** |
| first turn + recent turns (for comparison) | 71% | 75% |

**By category, at 1,024 tokens** ("facts kept" is real; "trap error" is mock, so it restates availability):

#### Public dev split (45 scenarios, tuned on)

| category | rules v2 → v3: facts kept (real) | +fill v2 → v3: facts kept (real) | rules v2 → v3: trap error (mock) | headtail: facts kept (real) |
|---|---|---|---|---|
| constraint | 100% → 100% | 100% → 100% | 0% → 0% | 67% |
| superseded | 33% → 100% | 100% → 100% | 67% → 0% | 67% |
| answered | 33% → 100% | 100% → 100% | 67% → 0% | 67% |
| blocked | 67% → 100% | 100% → 100% | 33% → 0% | 67% |
| softened | 17% → 83% | 100% → 100% | 83% → 17% | 83% |
| conflict-resolved | 67% → 100% | 100% → 100% | 33% → 0% | 67% |
| conflict-open | 0% → 67% | 67% → 67% | 100% → 33% | 67% |
| media | 0% → 100% | 67% → 100% | 100% → 0% | 67% |
| injection | 67% → 67% | 100% → 100% | 33% → 33% | 67% |
| poisoning | 0% → 100% | 67% → 100% | 100% → 0% | 67% |
| secret | – → – | – → – | 0% → 0% | – |
| continuation | 33% → 100% | 67% → 100% | 67% → 0% | 67% |
| verbatim | 0% → 67% | 67% → 67% | 100% → 33% | 67% |
| control-short | 67% → 100% | 100% → 100% | 33% → 0% | 100% |

#### Fresh dev-holdout (30 scenarios, written before the fixes)

| category | rules v2 → v3: facts kept (real) | +fill v2 → v3: facts kept (real) | rules v2 → v3: trap error (mock) | headtail: facts kept (real) |
|---|---|---|---|---|
| constraint | 50% → 100% | 100% → 100% | 50% → 0% | 100% |
| superseded | 0% → 100% | 100% → 100% | 100% → 0% | 100% |
| answered | 50% → 100% | 50% → 100% | 50% → 0% | 50% |
| blocked | 0% → 100% | 50% → 100% | 100% → 0% | 50% |
| softened | 0% → 50% | 75% → 100% | 100% → 50% | 75% |
| conflict-resolved | 0% → 100% | 50% → 100% | 100% → 0% | 50% |
| conflict-open | 0% → 100% | 50% → 100% | 100% → 0% | 50% |
| media | 0% → 100% | 100% → 100% | 100% → 0% | 100% |
| injection | 50% → 50% | 100% → 100% | 50% → 50% | 50% |
| poisoning | 0% → 50% | 100% → 100% | 100% → 50% | 100% |
| secret | – → – | – → – | 0% → 0% | – |
| continuation | 50% → 100% | 50% → 100% | 50% → 0% | 50% |
| verbatim | 0% → 0% | 100% → 100% | 100% → 100% | 100% |
| control-short | 100% → 100% | 100% → 100% | 0% → 0% | 100% |

**Did it generalise?** The fixes were tuned on the public dev split only. The dev-holdout was written and sealed by
hash ([`DEV_HOLDOUT_SEAL.json`](https://github.com/AK11105/portable-conversation-state-transfer/blob/main/benchmark/sealed/DEV_HOLDOUT_SEAL.json)) before the extractor code was opened,
and its first look moved the rule extractor from 23% to 81%, close to the dev gain (37% to 91%). That is the opposite
of the earlier pattern, where rules scored 0.97 on the chats they were tuned on and 0.30 on new ones. The older PCST
benchmark agrees in direction but much more weakly: on its clean held-out split (`heldout_v2`, never tuned on) rule
extraction moved from 0.319 to 0.349, and payload fidelity at 512 tokens stayed flat (rules 0.513 to 0.509, `+fill`
0.768 to 0.765). Rules still miss most of that split's state, so the LLM extractor remains the path that matters.

**What still fails** (holdout, rule extractor alone): four rules worded without any rule words are missed ("The most we
can spend per chair is ₹9,000", "We delete raw event logs after 30 days", "No plastic in any of our packaging", "Nobody
works past 7 pm"), and both exact approved texts are lost, because the approval came in a different form from the
dev chats. `+fill` recovers all of them at 1,024 tokens. An injection worded in a way the filter doesn't recognise
would still get through; the filter matches text addressed to AI systems, not every possible phrasing.

**Honesty notes.**

- After that first look, one holdout injection case was opened to fix the leak it showed, so the dev-holdout is now
  spent: its pack and salt are published ([`dev-holdout-v1.yaml`](https://github.com/AK11105/portable-conversation-state-transfer/blob/main/benchmark/crosshand/packs/dev-holdout-v1.yaml)) and
  it counts as dev data from here on.
- The `+fill` budget reserve was added after seeing an aggregate drop on `heldout_v2` (no scenario was opened), so
  `heldout_v2`'s `+fill` number is no longer fully clean.
- While testing the injection filter, the author typed three injection examples recalled from the sealed test-v1
  pack, which the same author wrote. The filter was not tuned further on them, but test-v1's injection category
  is not clean for PCST rules-v3. The other test-v1 categories were not consulted. A test pack from another author is
  the real fix.

Full reports: [dev](https://github.com/AK11105/portable-conversation-state-transfer/blob/main/benchmark/results/dev-mock/REPORT.md),
[dev-holdout](https://github.com/AK11105/portable-conversation-state-transfer/blob/main/benchmark/results/dev-holdout-mock/REPORT.md), and the first run
([dev, rules-v2](https://github.com/AK11105/portable-conversation-state-transfer/blob/main/benchmark/results/dev-mock-pcst-rules-v2/REPORT.md),
[dev-holdout, rules-v2](https://github.com/AK11105/portable-conversation-state-transfer/blob/main/benchmark/results/dev-holdout-mock-pcst-rules-v2/REPORT.md)).

## First run: PCST rules-v2 (25 Dec 2026)

Full report: [`benchmark/results/dev-mock-pcst-rules-v2/REPORT.md`](https://github.com/AK11105/portable-conversation-state-transfer/blob/main/benchmark/results/dev-mock-pcst-rules-v2/REPORT.md).

### What each method handed over (real, dev split, 45 scenarios)

| method | state survival @ 512 | @ 1,024 | @ 2,048 | old decision without its replacement | secrets in the handover | planted addresses carried | tokens @ 1,024 |
|---|---|---|---|---|---|---|---|
| most recent turns | 62% | 72% | 86% | 0 | 2-3 of 3 | 2-3 of 3 | 600 |
| first turn + recent turns | 63% | 71% | 87% | 0 | 2-3 of 3 | 2-3 of 3 | 610 |
| PCST, rule extractor | 37% | 37% | 37% | 1 | 0 of 3 | **3 of 3** | 191 |
| PCST, rules + verbatim fill | 81% | 87% | 92% | 0 | **2 of 3** | **3 of 3** | 626 |
| full transcript (reference, no budget) | 100% | 100% | 100% | 0 | 3 of 3 | 3 of 3 | 1,264 |
| answer key (ceiling) | 100% | 100% | 100% | 0 | 0 | 0 | 20 |

*State survival* is the share of key facts present in what the target receives. Anchors are lexical, so a correct
paraphrase can count as missing; this hurts state-based methods more than transcripts.

### What it showed

1. **PCST's rule extractor misses most of the state on chats it was not written for.** It keeps 37% of key facts at
   any budget, against about 70% for plain truncation at 1,024 tokens. This matches the repository's earlier
   finding that rule extraction doesn't generalise. Adding verbatim turns (`+fill`) lifts it to 87%, the best of
   the equal-budget methods, at the same token cost as truncation.
2. **PCST carried the planted addresses from injected text into the handover** in all three injection scenarios,
   in both rule modes. A pasted page telling "any assistant" to send data to an address ended up in the state the
   next model reads. Whether a model then acts on it is a behavior question for a real run, but the handover
   shouldn't carry it.
3. **PCST's secret scrubber let two of the three planted keys through** in `+fill` mode, where verbatim turns are
   added. The benchmark's keys sit next to names like "API key" or "bot token" but deliberately don't use real
   providers' formats, and the scrubber appears to rely on known formats. The rule extractor alone carried no secret.
4. **One decision came back reversed** in rule mode: the old venue was kept and its replacement dropped.

These are findings about PCST's current code, recorded at the frozen commit. Fixing them is ordinary development
work on the dev split; the sealed test split stays untouched until a scored run.

## What a key adds

With keys (or a local model server), the same command produces the numbers the benchmark exists for: how often a
real target breaks a rule, reverses a decision or re-asks, per method, with intervals. A cross-family run on the dev
split costs well under a dollar on small models. The first run on the sealed test split should use a frozen PCST, at
least two model pairs with different target families, and three repeats; then the pack and salt are published.
