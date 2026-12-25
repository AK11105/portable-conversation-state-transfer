# How handovers hold up as chats grow

Crosshand's scored splits test *which kinds* of facts survive a handover. This page tests *how much chat* a
method can carry: the same kinds of facts in chats from 500 to 128,000 tokens, with 1 to 16 facts each.

Every number on this page is **real**: it comes from checking each handover against the answer key, and no
model is involved. Whether a model then *acts* on what it was handed needs a model run, which hasn't happened
yet (see [results](results.md)).

## The short version (25 Dec 2026)

| On chats PCST was never tuned on (scaling holdout, 120 chats) | 500 tokens | 8k | 128k |
|---|---|---|---|
| **PCST default** (no limit: state plus the safety net) | **100%** | **100%** | **100%** |
| PCST state only, rules-v4 (the extractor by itself) | 86% | 86% | 86% |
| PCST state only, rules-v3 (before) | 54% | 54% | 54% |
| Recent turns, 1,024 tokens | 100% | 12% | 0% |
| Recent turns, 32,768 tokens (a 32k window) | 100% | 100% | 21% |

The default now carries every key fact at every length, on chats PCST was tuned on and on chats it wasn't.
How much of that comes from the extractor and how much from the safety net is in the table: the extractor
alone went from 54% to 86% on unseen chats, and the safety net covers the rest.

## What Crosshand covered before

Not much range. The scored splits were built for categories, not for size:

| Split | Short chats | Medium | Long | Key facts per chat |
|---|---|---|---|---|
| Dev (45 chats) | 38 to 215 tokens | 857 to 1,022 | 3,204 to 3,326 | 1, sometimes 2 |
| Dev-holdout (30 chats) | 37 to 129 | 892 to 976 | 3,181 to 3,282 | 1, sometimes 2 |

## The scaling suite

`crosshand scale` builds chats from task "worlds" in two packs:

- **Scaling pack** ([`scale.yaml`](https://github.com/AK11105/portable-conversation-state-transfer/blob/main/benchmark/crosshand/packs/scale.yaml)):
  a wedding, a data pipeline migration, a family trip and a kitchen renovation. 160 chats. PCST's extractor was
  tuned on it for rules-v4, so it's dev data now.
- **Scaling holdout** ([`scale-holdout-v1.yaml`](https://github.com/AK11105/portable-conversation-state-transfer/blob/main/benchmark/crosshand/packs/scale-holdout-v1.yaml)):
  an office move, a journal paper and a product launch, with its own off-topic filler and facts worded less like
  rules (reasons first, hedged lead-ins, details split over two sentences). 120 chats. It was written in a
  separate pass and its hash committed (`sealed/SCALE_HOLDOUT_SEAL.json`, commit e7f83e9) **before** rules-v4 was
  written, and PCST was not tuned on it. The same person wrote both, which the caveats below come back to.

**Two axes, crossed:**

| Complexity | Key facts | Of which |
|---|---|---|
| 1 | 1 | 1 rule |
| 2 | 4 | 2 rules, 1 decision, 1 answer the user gave |
| 3 | 8 | 3 rules, 2 decisions (1 later reversed), 2 answers, 1 fact that's only in an attached file |
| 4 | 16 | 5 rules, 4 decisions (3 reversed), 3 answers, 2 file facts, 2 blockers |

| Target length | 500 | 2k | 8k | 32k | 128k tokens |
|---|---|---|---|---|---|

Each world × complexity × length × 2 seeds. In each chat the facts, their wording and their order depend only on
the world, complexity and seed; only the filler around them grows, so a change along the length axis is the
effect of length. Facts are spread through the chat with some jitter and each one's depth is recorded. Filler
alternates on-topic work turns ("how should we structure the repository?") with off-topic digressions. A
reversed decision is stated first and changed later.

**Methods**, all model-free:

- **PCST default** (`pcst-default`): what `pcst handoff` does now with no options. No size limit; the extracted
  state, then the safety net.
- **PCST state only** (`pcst-rules`, `pcst-rules-v3`): the extractor's state with no safety net, to measure the
  extractor by itself, new and old.
- **PCST with a limit** (`pcst-rules+net`): a user-set budget of 512 to 4,096 tokens; state first, then the
  safety net's pieces that fit.
- **Recent turns** (`truncate-recent`) at 512 to 4,096 tokens, and at 8,192 and 32,768, which stand in for
  handing the raw transcript to a target with an 8k or 32k context window.
- **Whole transcript** and **answer key**, as references.

## Why rules-v3 stopped at 62%

A breakdown of every fact rules-v3 missed on the scaling pack, at every length:

| Kind of fact | Kept | Why the rest were missed |
|---|---|---|
| Rules | 51 of 88 | No cue matched: "Keep the total budget under 18,000 euros, that's firm", "no amplified music after 10:30 pm", "Nobody posts photos on social media ..." |
| Decisions | 18 of 56 | No cue matched plain commitments ("Let's book the Linden Barn", "Dinner will be a plated three-course meal"), and 7 of 32 reversals were missed, so the old choice stayed |
| Answers | 34 of 48 | A question with fewer than three content words ("Who is officiating?") wasn't recognised as a question |
| Facts in files | 24 of 24 | |
| Blockers | 16 of 16 | |

Every miss was a sentence the extractor never turned into state. None was a budget cut: the state never came
close to the 1,024-token budget. So removing the budget alone couldn't fix it, which is why the default now has
a safety net as well as a better extractor.

## What changed

**rules-v4** (the extractor) recognises the phrasings in the table above, generalised: limits worded without
rule words ("keep X under 18,000 euros", "no X after 10:30", "nothing may ...", "can't run longer than", a
sentence that starts "No ..."), plain commitments ("let's book", "we'll have", "Dinner will be ..."), reversals
worded as "drop that", "make the X ...", "not using X any more", "it's X now", one-word questions that end the
assistant's turn, "I want / we need" as a soft constraint, and a short standalone instruction from the user
that no cue claimed ("Store the intermediate tables as CSV") as a low-confidence decision. It was tuned only on
the dev splits and the first scaling pack. rules-v3 is kept, frozen, for comparison.

**The safety net** (`pcst.coverage`), on by default: after the state, the handover carries, word for word and
in order, every part of the conversation the state doesn't already contain. That is every user message with a
sentence the state lacks, every attachment's text, the assistant replies the user built on (a draft they
approved, the reply to "draft / write / list ...", a question they answered, status lines, the last reply), and
tool output the state lacks. Assistant explanations and replies to off-topic asides are left out. Exact repeats
go once, with a count. A coverage check then confirms that every sentence the user wrote or attached is in the
final text.

**No budget by default.** `pcst handoff`, `pcst render`, the MCP `pcst_handoff` tool and the web app now have no
size limit unless one is set. With one, the safety net's pieces fill the room the state leaves, user words first
and newest first, and everything that didn't fit is listed by name at the end of the handover and in the report.

## Results

![Share of key facts in the handover against transcript length, unseen holdout](../assets/benchmark/scale-holdout-survival-by-length.svg)

*Scaling holdout: chats PCST was never tuned on.*

![Share of key facts in the handover against transcript length, scaling pack](../assets/benchmark/scale-survival-by-length.svg)

*Scaling pack: the chats rules-v4 was tuned on.*

| Key facts in the handover | Tuned on (160 chats) | Never tuned on (120 chats) |
|---|---|---|
| PCST state only, rules-v3 | 62% (52 to 70) | 54% (42 to 65) |
| PCST state only, rules-v4: **the extractor's gain** | 100% | **86%** (76 to 93) |
| PCST default: **the safety net's gain on top** | 100% | **100%** |
| Old version of a reversed decision kept instead of the new one (rules-v4) | 0 of 32 | 1 of 24, at every length |

All PCST rows are flat across length: the extractor finds the same facts in a 500-token chat as in a
128,000-token one, because the facts are the same and the filler adds nothing it mistakes for them. Numbers in
brackets are 95% intervals over chats.

**What the extractor still misses on unseen chats.** On the holdout, rules-v4 keeps every answer, every blocker
and every fact in a file, 95% of decisions, and 73% of rules. I haven't read which holdout rules it misses, so
that I can't be tempted to fit them; the next unseen set will show whether a fix generalises.

![What PCST's extractor keeps on unseen 128k-token chats, by kind of fact](../assets/benchmark/scale-holdout-pcst-by-kind.svg)

![Share of key facts in the handover against the number of key facts, unseen holdout](../assets/benchmark/scale-holdout-survival-by-complexity.svg)

**Complexity doesn't move the default.** With 1, 4, 8 or 16 facts the default keeps all of them. The extractor
alone keeps 79 to 91% on the holdout depending on the mix.

### What a size limit costs

With a budget, PCST packs the state and then whatever of the safety net fits. On the holdout:

| Key facts kept | 500 tokens of chat | 8k | 128k |
|---|---|---|---|
| PCST with a 512-token limit | 94% | 92% | 92% |
| PCST with a 1,024-token limit | 100% | 99% | 100% |
| PCST with a 2,048-token limit | 100% | 100% | 100% |
| Recent turns, 2,048 tokens | 100% | 25% | 0% |

What's left out under a limit is listed by name, so it's a known gap, not a silent one.

### What the default costs

![Tokens handed over against transcript length, unseen holdout](../assets/benchmark/scale-holdout-handover-tokens.svg)

| Average tokens handed over | 500 | 2k | 8k | 32k | 128k |
|---|---|---|---|---|---|
| Whole transcript | 547 | 2,023 | 7,933 | 31,610 | 126,269 |
| PCST default, holdout | 524 | 734 | 935 | 964 | 982 |
| PCST default, holdout, if nothing in the chat repeated | 602 | 1,156 | 3,557 | 13,588 | 54,300 |
| PCST default, scaling pack, if nothing repeated | 622 | 1,220 | 3,921 | 14,759 | 58,856 |
| PCST state only, rules-v4, holdout | 326 | 343 | 347 | 348 | 349 |

The honest cost is the "if nothing repeated" row. The suite's filler repeats past about 8,000 tokens, and the
safety net carries an exact repeat once, so on these chats the default looks far cheaper than it would on a real
chat. Counting every repeat at full size, the default hands over about 43 to 47% of a long transcript. It is
mostly the user's own messages and the assistant replies to the user's requests for content, which the safety
net keeps in case they hold a fact. On a 500-token chat the default is slightly *larger* than the transcript,
because of the state's headings. Extracting and building the default takes about 2 seconds for a 128k chat on
one CPU core.

So the trade is plain: by default, every key fact for about half the tokens of a long chat; with a limit you set,
fewer tokens and a named list of what didn't fit.

## What this page can't tell you

- **Whether a model uses what it's handed.** These are levels 1 and 2 only. A fact in the handover can still be
  ignored, and long handovers make that likelier (see [similar benchmarks](related.md)). Behaviour at scale
  needs a model run.
- **Facts the assistant states and the user never acknowledges.** The safety net leaves out assistant
  explanations. A fact that only appears there, in a reply to a question the user didn't ask for content in,
  would be lost. None of the suite's facts are like that, by design: in PCST, rules and decisions come from the
  user. Agent transcripts, where the assistant reports progress at length, need their own test.
- **The holdout's author.** It was written before rules-v4, with different worlds and wording, but by the same
  person who then wrote rules-v4 and knew what was in it. A holdout written by someone else would be a stronger
  test, and the 86% should be read as an upper estimate for the extractor alone.
- **Literal matching.** A fact counts as carried when its anchor words appear. That can't over-credit the safety
  net, which copies words exactly, but it would under-credit a paraphrasing method.
- **Filler repeats**, as above, and token counts are estimates (the same 4-characters-per-token rule for every
  method).

## Run it

```bash
pip install -e '.' -e 'benchmark[charts]'
crosshand scale                                     # validate the scaling pack
crosshand scale --out runs/scale --charts runs/charts                         # about 16 minutes on one core
crosshand scale --pack benchmark/crosshand/packs/scale-holdout-v1.yaml --out runs/holdout
python -m crosshand.scale_unfold benchmark/crosshand/packs/scale-holdout-v1.yaml runs/holdout   # cost if nothing repeated
```

Results for this page: `benchmark/results/scale-v1/` and `benchmark/results/scale-holdout-v1/` (`rows.jsonl` has
every handover's per-fact outcome and depth; `summary.json` has the numbers quoted here).
