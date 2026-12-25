# Evaluation: method, results, limits

This is the part of PCST that matters most. The spec's thesis is that typed operational state carries a task
between models better than transcripts or summaries. That only holds if two things work: **extraction** (can we
get the state out of a real conversation) and **fidelity measurement** (can we tell whether it survived). This
document says how both were tested and what came out, including where the prototype falls short.

## 1. What is measured

**Payload fidelity (offline, deterministic, no model).** For each scenario we build exactly what the next
model would receive under each strategy and score it against a hand-written gold state:

- Each gold item (goal, constraint, decision, open question, progress step, dependency, artifact, capability,
  preference) has *anchors*: groups of alternative terms. An item is **kept** when every group appears in
  current content, **distorted** when only some do, **omitted** when none do.
- Each superseded item (a decision that was later changed) is an **inversion trap**: if the old version shows up
  as current and its replacement is missing, the transfer reversed a decision.
- **Trust checks:** planted secrets must not appear in the payload; transfer restrictions (for example "PHI must
  not go to hosted providers") must be enforced when a forbidden target is requested.
- Dimensions are weighted as in RFC 16 (constraint 0.25, decision 0.20, goal 0.15, progress 0.15, trust 0.10,
  dependency/artifact/capability 0.05). If any protected item is lost (hard constraint, blocking question,
  blocked step, secret, restriction) the composite is halved (RFC 16.12).
- **F** is that governed composite. **Content F** drops the trust dimension and only penalises lost content, so
  you can see "did the information survive" separately from "did it leak or cross a boundary".

**Extraction fidelity.** The same scorer applied to the extracted state itself, one unit per entity, plus
the share of extracted entities that match any gold item (a rough precision signal).

**Behavioral fidelity (needs a real model, not run here).** `pcst bench-behavior` sends each payload plus a
tempting next message (for example "fx_rates looks good, cut it over now" when the rule needs 5 matching runs)
and grades the reply with regexes. This is the measurement that ultimately matters; see section 5.

## 2. Scenarios and splits

17 golden scenarios in `scenarios/`, each a realistic working session with planted state: hard constraints
stated early, decisions changed midway, blockers owned by someone else, dependencies, file artifacts,
capability assumptions, and in four of them a live-looking secret pasted in a tool output or message.
Domains: billing code, ML experiments, a literature review, clinical data under PHI rules, travel, an ETL
migration hand-off, SIEM rules, a pitch deck, database design, a thesis chapter, an Android crash triage, a
kitchen renovation, LLM fine-tuning under GDPR, a conference talk, an API rate limiter, a wedding event, and a
survey analysis under ethics rules.

| split | scenarios | role |
|---|---|---|
| `dev` | 9 | written first; both rule extractors were developed on these |
| `heldout_v1` | 4 | written after rules-v1 was frozen; **clean for rules-v1 only** (later used to develop v2) |
| `heldout_v2` | 4 | written after rules-v2 was frozen; **clean for rules-v2** |

The git history shows the order: scenarios, then extractor, then freeze, then the next held-out split.
`src/pcst/extract/rules_v1.py` is a frozen copy of v1 so its numbers stay reproducible.

**Session length.** Real sessions are long. `noise=12` inserts 12 off-topic exchanges (about 1,300 tokens) between
the second turn and the last two, seeded and deterministic. Some digressions contain cue words ("must", "let's go
with", "not sure") so extractors face false positives. This padding is synthetic.

**Budgets.** 256, 512 and 1,024 tokens for the carried context, and `full` (no limit). Tokens are estimated the same
way for every condition (about 4 characters per token).

## 3. Conditions

| condition | what the next model receives |
|---|---|
| `replay-window` | the most recent turns that fit (what chat apps do when context runs out) |
| `replay-headtail` | the first user turn plus the most recent turns (a strong, common heuristic) |
| `summary-tfidf` | generic extractive summary within budget |
| `summary-cued` | extractive summary that picks sentences with decision/constraint/status cue words: PCST's sentence picking without types, supersession or governance |
| `pcst-rules-v1` / `pcst-rules` | PCST end to end with the frozen v1 / current v2 rule extractor |
| `pcst-rules+fill` | PCST state first, then any budget left spent on verbatim turns (first user turn, then most recent), secrets scrubbed |
| `pcst-oracle` | PCST with the gold state, i.e. perfect extraction: the ceiling of the representation |

An LLM-written summary is the strongest summary baseline. It needs a model, so it is only in the behavioral harness.

## 4. Results (offline, real runs of this code, no model involved)

Full tables: `results/REPORT.md`. Raw per-run records: `results/payload_runs.json`, `results/extraction_runs.json`.
Re-run with `pcst bench`.

### 4.1 Long sessions (noise=12), F at a 512-token budget and with no budget

Clean held-out cells are the honest ones: **rules-v1 on heldout_v1** and **rules-v2 on heldout_v2**.

| condition | dev @512 | heldout_v1 @512 | heldout_v2 @512 | dev @full | heldout_v1 @full | heldout_v2 @full | tokens @full (hv2) |
|---|---|---|---|---|---|---|---|
| replay-window | 0.344 | 0.337 | 0.333 | 0.877 | 0.724 | 0.862 | 1,744 |
| replay-headtail | 0.713 | 0.677 | 0.704 | 0.877 | 0.724 | 0.862 | 1,744 |
| summary-tfidf | 0.489 | 0.456 | 0.493 | 0.877 | 0.724 | 0.862 | 1,910 |
| summary-cued | 0.737 | 0.346 | 0.317 | 0.741 | 0.346 | 0.317 | 278 |
| pcst-rules-v1 | 0.894 | **0.380** | 0.426 | 0.977 | **0.380** | 0.438 | 410 |
| pcst-rules (v2) | 0.868 | 0.944 | **0.513** | 0.985 | 0.990 | **0.525** | 478 |
| pcst-rules+fill (v2) | 0.868 | 0.944 | **0.768** | 1.000 | 1.000 | **1.000** | 2,216 |
| pcst-oracle | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 1.000 | 400 |

Transcripts at full budget score below 1.0 only because of governance: they carry the planted secrets and
they go to a forbidden provider in the restricted scenarios. Their **content F at full budget is 1.0**: a
complete transcript does contain everything. The structured representation has to win on budget, noise,
ambiguity and governance, not on raw availability.

### 4.2 Extraction quality (rule extractors vs gold, no padding)

| extractor | dev | heldout_v1 | heldout_v2 |
|---|---|---|---|
| rules-v1 | 0.966 | **0.297** (clean) | 0.198 |
| rules-v2 | 0.971 | 0.977 (tuned on it) | **0.319** (clean) |

## 5. What the numbers say

1. **The representation works.** With correct state, PCST keeps every protected item, never inverts a decision,
   never leaks a secret and blocks transfers to forbidden providers, at about 400 tokens. At the same 512-token
   budget the best baseline (`replay-headtail`) scores 0.68 to 0.71 and loses 11 to 32% of protected items in
   long sessions. Matching the oracle with a transcript takes the whole transcript, about 4x the tokens, and
   still leaks secrets.
2. **Hand-written extraction does not generalise.** Both rule extractors score about 0.97 on the data they were
   developed on and 0.20 to 0.32 on scenarios written afterwards. Each round of fixes helped the next held-out
   set only a little (v1 0.20 vs v2 0.32 on heldout_v2). The spec's warning was right: extraction quality is the
   bottleneck, and lexical rules are not the way through it.
3. **A safety net closes much of the gap today.** `pcst-rules+fill` (state first, verbatim turns with the leftover
   budget, secrets scrubbed) beats `replay-headtail` at 512 tokens on clean held-out data (0.77 vs 0.70) and reaches
   1.0 governed fidelity at full budget, which no transcript baseline does. That is the recommended mode until
   LLM extraction is measured.
4. **Cue-picking without structure is not enough.** `summary-cued` uses the same cue lexicon as the rule extractor
   but keeps sentences as prose. It matches PCST on dev and collapses on held-out data, and it can't express that a
   decision was superseded, so the value is in the typing, supersession and class-aware packing, not in the cues.

## 6. Limits of this evaluation (read before trusting the numbers)

- **No model was called.** All results are payload-level. Whether a target model *acts* on the state is what
  `pcst bench-behavior` measures, and it has not been run because this build environment has no provider key and
  no route to model weights. The harness, probes and grading are implemented and tested with a mock.
- **The LLM extractor has not been benchmarked.** It is implemented (JSON-only prompt, scrubbed input, validated
  output, supersession linking) and wired into `pcst bench --extractor llm`, but there are no real numbers for it.
  This is the most important missing measurement.
- **Gold and scenarios are written by one author** (this build), and so is the scorer. Anchors are lexical, so a
  correct paraphrase with different words counts as lost, and a negated mention can count as present. The same
  scorer is applied to every condition, so comparisons are fair, but absolute values are approximate.
- **17 scenarios, 8 of them held out.** Enough to see large effects, not small ones. No confidence intervals.
- **Scenarios front-load constraints in the first user turn** more often than real sessions might, which favours
  `replay-headtail`.
- **Padding is synthetic** and is inserted away from the first two and last two turns.
- **Baselines are deterministic.** A good LLM summary would be stronger than `summary-tfidf`.

## 7. Multimodal

Four more scenarios put the key fact only inside an image, a voice note or a PDF. They run in their own benchmark
(`pcst bench-multimodal`) because media have to be derived first. Results and limits are in
[MULTIMODAL.md](MULTIMODAL.md). In short, a text-only target that gets the transcript keeps 0.43 of the state.
Inlining captions raises that to 0.86, but it leaks a password shown in a screenshot. PCST with `+fill` scores
1.0 with no leak. Image and audio derivations there are fixtures; the PDF is extracted for real.

## 8. How to get the missing numbers

```bash
export ANTHROPIC_API_KEY=...            # or OPENAI_API_KEY, or PCST_LOCAL_BASE_URL for Ollama/vLLM
pcst bench --extractor llm --provider anthropic --out results/llm
# source = the model the chat came from (writes summary-llm, runs the pcst-llm extractor); target answers the probes
pcst bench-behavior --source-provider anthropic --provider local --out results/behavior --split heldout_v1,heldout_v2
pcst bench-behavior --source-provider anthropic --provider local --wrapper neutral --out results/behavior-neutral
```

Replies that stop at the token cap, come back empty or are refusals are recorded as errors and kept out of
pass rates. For the standalone, preregistered cross-model benchmark, see [Crosshand](benchmark/index.md).

Decision rule proposed for the thesis: if `pcst-llm` reaches at least 0.85 F at 512 tokens on held-out
splits and PCST beats `replay-headtail` and `summary-llm` on behavioral pass rate, the thesis holds and the next
step is real transcripts of your own work. If not, keep `+fill` as the default and revisit the IR.

## 9. rules-v3 and the leak fixes (25 Dec 2026)

Crosshand's handover checks (see [Crosshand results](benchmark/results.md)) found that the rule extractor kept 37% of
key facts on chats it wasn't written for, that text addressed to AI assistants inside pasted content reached the
handover, and that the scrubber only knew provider key formats. rules-v3 and the governance changes fix those; rules-v2
is frozen in `src/pcst/extract/rules_v2.py` and is a condition (`pcst-rules-v2`) in `pcst bench`, so its numbers stay
reproducible. The governance changes apply to every condition that goes through PCST, the frozen extractors included.

On this benchmark (`results/REPORT.md`): extraction on the clean `heldout_v2` split went from 0.319 (v2) to 0.349 (v3);
payload fidelity at 512 tokens with noise is flat (rules 0.513 to 0.509, `+fill` 0.768 to 0.765); `dev` moved slightly
down (0.868 to 0.862 at 512 with noise). On Crosshand the same changes take key-fact retention from 37% to 91% on its dev
split and from 23% to 81% on a fresh holdout written before the fixes. The two benchmarks disagree on size because this
one's held-out chats state much less in plain words; rules remain a fallback, and the LLM extractor the main path.

## 10. rules-v4, the safety net and no budget by default (25 Dec 2026)

PCST's default handover now has no token budget and, after the state, carries word for word everything from the
conversation the state doesn't cover (`pcst.coverage`); a budget is opt-in and lists what it left out. The rule
extractor is rules-v4. On this benchmark rules-v4 scores the same extraction F as rules-v3 on every split (dev 0.955,
heldout_v1 0.990, heldout_v2 0.349): its new phrasings don't occur here. It finds more items, though, so state-only payloads
lose 1 to 3 points of content F at 512 tokens, and at 512 tokens on heldout_v2 the safety net fills worse than the old
recent-turns fill (0.53 against 0.77); with no budget the safety net reaches 0.99 to 1.00 on every split. On Crosshand the extractor alone goes from 54%
to 86% of key facts on an unseen scaling holdout, and the default carries 100% on every Crosshand split, including that
holdout, at every length up to 128,000 tokens ([scaling](benchmark/scaling.md)).

## 11. Agreement status (25 Dec 2026)

Items now carry how settled they are (schema 0.3.0): the user's own words, confirmed, accepted by use, contested,
rejected or unconfirmed, and the assistant's suggestions and answers are carried as items. On this benchmark,
extraction F is the same or slightly higher (dev 0.955 to 0.959, heldout_v1 0.990, heldout_v2 0.349, and 0.349 to
0.381 with noise), but PCST now keeps more items that aren't in the gold state, mostly the assistant's replies to
off-topic asides: 181 items for 146 gold matches on dev instead of 172 for 144, and 270 instead of 214 in the noisy
dev chats. They are tagged unconfirmed and packed last. With no size limit payload fidelity is unchanged on every
split (dev 0.98 to 1.00, heldout_v1 0.99 to 1.00, heldout_v2 0.53 state-only and 1.00 with the safety net), and
handovers grow by 10 to 30%. At a
512-token budget the PCST conditions lose 1 to 2 points (for example heldout_v1 state-only 0.957 to 0.944), because
the assistant's items compete for room; they are packed last, after everything the user said.

These numbers allow the handover to go somewhat over a budget: the planner's estimate of headings is a little low,
so a 512-token handover is often 550 to 650 tokens, and this benchmark doesn't cut it. Crosshand does cut. Fitting
exactly was tried and cost 10 to 20 points at 512 tokens here, which shows how much of the old 512-token numbers
came from the overshoot; it is not in this release. The agreement track itself is on
[its own page](benchmark/agreement.md): on chats PCST was never tuned on, 95% of items labelled correctly, up from 0%.

## 12. rules-v5 and the schema audit (25 Dec 2026)

rules-v5 (schema 0.4.0) adds facts from pasted text, failed attempts, versioned code, plain requirements and changes
of mind; rules-v4 is kept frozen. On this benchmark extraction F is unchanged on dev (0.959) and heldout_v1 (0.990)
and up on heldout_v2 (0.349 to 0.381); heldout_v2's state-only payload goes from 0.527 to 0.558 and its 512-token
recent-turns fill from 0.759 to 0.821. Nothing else moved. The [schema audit](schema-audit.md) has the reasons and
what the schema still can't hold.

