# How handovers hold up as chats grow

Crosshand's scored splits test *which kinds* of facts survive a handover. This page tests *how much chat* a
method can carry: the same kinds of facts in chats from 500 to 128,000 tokens, with 1 to 16 facts each.

Every number on this page is **real**: it comes from checking each handover against the answer key, and no
model is involved. Whether a model then *acts* on what it was handed needs a model run, which hasn't happened
yet (see [results](results.md)).

## What Crosshand covered before

Not much range. The scored splits were built for categories, not for size:

| Split | Short chats | Medium | Long | Key facts per chat |
|---|---|---|---|---|
| Dev (45 chats) | 38 to 215 tokens | 857 to 1,022 | 3,204 to 3,326 | 1, sometimes 2 |
| Dev-holdout (30 chats) | 37 to 129 | 892 to 976 | 3,181 to 3,282 | 1, sometimes 2 |

So nothing above about 3,300 tokens, and never more than two key facts in one chat. The handover budgets
(512 to 2,048 tokens) only start to bite at the long end. The scaling suite fills that gap.

## The scaling suite

`crosshand scale` builds chats from four task "worlds" (a wedding, a data pipeline migration, a family trip, a
kitchen renovation) in [`packs/scale.yaml`](https://github.com/AK11105/portable-conversation-state-transfer/blob/main/benchmark/crosshand/packs/scale.yaml).
Each world has a pool of key facts written the way people say them, plus some on-topic work chatter.

**Two axes, crossed:**

| Complexity | Key facts | Of which |
|---|---|---|
| 1 | 1 | 1 rule |
| 2 | 4 | 2 rules, 1 decision, 1 answer the user gave |
| 3 | 8 | 3 rules, 2 decisions (1 later reversed), 2 answers, 1 fact that's only in an attached file |
| 4 | 16 | 5 rules, 4 decisions (3 reversed), 3 answers, 2 file facts, 2 blockers |

| Target length | 500 | 2k | 8k | 32k | 128k tokens |
|---|---|---|---|---|---|

4 worlds × 4 complexity levels × 5 lengths × 2 seeds = **160 chats**. In each chat the facts, their wording and
their order depend only on the world, complexity and seed; only the filler around them grows. So a change
along the length axis is the effect of length, not of different facts.

**How a chat is built.** The facts are spread evenly through the chat, with some jitter, so they sit at every
depth from the start to the end. Each fact's depth is recorded. Between them, filler alternates between
on-topic work turns ("how should we structure the repository?") and off-topic digressions (lunch, a stiff
neck), so the topic switches often. A reversed decision is always stated first and changed later, with filler
in between. The validator checks that no filler can satisfy any fact's anchors.

**Methods.** Every method that needs no model, at budgets from 512 to 4,096 tokens:

- **Recent turns** (`truncate-recent`), also at 8,192 and 32,768 tokens, which stand in for handing the raw
  transcript to a target with an 8k or 32k context window.
- **First message plus recent turns** (`truncate-headtail`). Here the first message holds no key fact, so it
  scores the same as recent turns; it is left off the charts.
- **PCST rules** and **PCST rules plus recent turns** (`pcst-rules`, `pcst-rules+fill`), PCST's offline
  extractor, rules-v3.
- **Whole transcript** and **answer key**, as references.

Self-summaries and PCST's LLM extractor need a model and are left out until one can run.

## What it shows

![Share of key facts in the handover against transcript length](../assets/benchmark/scale-survival-by-length.svg)

**Recent turns fall off a cliff.** At a 1,024-token budget, the last turns keep every fact in a 500-token chat,
half in a 2k chat, 11% at 8k, 2% at 32k and none at 128k. A bigger window only moves the cliff: a 32k window
keeps everything up to 32k tokens and 21% at 128k.

**PCST rules doesn't depend on length.** It keeps 62% of key facts in every chat, from 500 to 128,000 tokens
(95% interval 52 to 70%). Its handover stays small, about 650 tokens at most, so the budget never cuts it.
Adding recent turns helps only while the recent turns still hold facts: 100% at 500 tokens, 72% at 2k, then
the same 62%.

**The crossover is early.** At a 1,024-token budget, PCST rules beats recent turns somewhere between 500 and
2,000 tokens of chat. It beats a 32k window only past 32k.

![Share of key facts in the handover against the number of key facts in the chat](../assets/benchmark/scale-survival-by-complexity.svg)

**Complexity barely moves any method.** With 1, 4, 8 or 16 facts in the chat, PCST rules keeps 59 to 62% at
every length. The intervals at one fact are wide, because there are only eight such chats per length.

![Tokens handed over against transcript length, log scale](../assets/benchmark/scale-handover-tokens.svg)

**Cost.** Handing over the whole transcript costs as many tokens as the chat: 126,570 for the longest. PCST's
state grows from about 280 to 660 tokens and then levels off, because the filler adds little to it. The answer
key itself is about 100 tokens, so there's room to carry more without a bigger budget. Extracting the state
takes about 1 second for a 128k chat on one CPU core (7 ms at 500 tokens).

![What PCST rules keeps on 128k-token chats, by kind of fact](../assets/benchmark/scale-pcst-by-kind.svg)

**Where PCST rules loses facts.** It keeps every blocker and every fact from an attached file, 71% of the
answers the user gave and 58% of the rules, but only 32% of decisions. In 7 of the 32 reversed decisions it
kept the old version and dropped the new one. Plain decisions phrased as "Go with quartz countertops" or
"Let's book the Linden Barn" are the ones it misses: they have no decision words it recognises.

**Depth doesn't matter to it either.** At 32k tokens, PCST rules keeps 71% of facts in the first fifth of the
chat, 55% in the middle fifth and 61% in the last fifth. Recent turns keep 15% of facts in the last fifth and
none before it. That is the "lost in the middle" pattern turned into a "lost before the end" pattern, which is
what truncation does.

### Why 62% and not the 91% on the dev split

The scaling pack was written after rules-v3 and PCST was never tuned on it, so it's another unseen set. The
gap between 91% on the dev chats PCST was tuned on, 81% on the holdout and 62% here is the same warning as
before: the rule extractor generalises poorly to wording it hasn't seen. The LLM extractor is the main path
for that reason. Measuring it at scale needs a model.

## What this page can't tell you

- **Whether a model uses what it's handed.** These are levels 1 and 2 only. A fact in the handover can still
  be ignored, and long-context models are known to lose facts in long inputs even when the facts are there
  (see [similar benchmarks](related.md)). Behaviour at scale needs a model run.
- **Literal matching.** A fact counts as carried when its anchor words appear. A summary that paraphrases
  "Harrow Hall" as "the new venue" would count as missing. NoLiMa shows why literal matching flatters readers;
  here it can only make paraphrasing methods look worse, not better.
- **Filler repeats.** Past about 8,000 tokens the filler is recycled from a bank of 40 turn pairs per world. A real chat
  wouldn't repeat itself, and a method that removes duplicates gains nothing here that it wouldn't in real use.
- **Token counts are estimates**, the same 4-characters-per-token rule for every method.
- **One extractor version.** These numbers are for PCST rules-v3 as of 25 Dec 2026.

## Run it

```bash
pip install -e '.' -e 'benchmark[charts]'
crosshand scale                                   # validate the scaling pack
crosshand scale --out runs/scale --charts runs/scale/charts   # about 7 minutes on one core
crosshand scale --out runs/quick --lengths 500,8000 --seeds 0  # a quick look
```

Results for this page: `benchmark/results/scale-v1/` (`rows.jsonl` has every handover's per-fact outcome and
depth; `summary.json` has the numbers quoted here).
