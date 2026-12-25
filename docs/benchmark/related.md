# How Crosshand compares with similar benchmarks

Two families of public benchmarks sit close to Crosshand. **Long-context and long-memory benchmarks** ask
whether a model can use a long input. **Handoff benchmarks** ask what survives when work passes from one agent
or model to another. Crosshand is in the second family, and its [scaling suite](scaling.md) borrows its design
from the first.

## Long-context and long-memory benchmarks

| Benchmark | What it tests | Lengths | What Crosshand borrowed |
|---|---|---|---|
| [Needle in a haystack](https://github.com/gkamradt/LLMTest_NeedleInAHaystack) (Kamradt, 2023) | Find one planted sentence in unrelated text | Up to the model's window | The length × depth grid: every fact's position is recorded |
| [Lost in the Middle](https://arxiv.org/abs/2307.03172) (Liu et al., TACL 2024) | Whether the position of the relevant passage matters | A few thousand tokens | Reporting results by depth, not only on average |
| [RULER](https://arxiv.org/abs/2404.06654) (Hsieh et al., NVIDIA, 2024) | 13 synthetic tasks in 4 groups: retrieval, multi-hop tracing, aggregation, QA | 4k to 128k | Controlled, generated lengths; several keys per input; tracking a value that changes (our reversed decisions) |
| [NoLiMa](https://arxiv.org/abs/2502.05167) (Modarressi et al., 2025) | Needles that share almost no words with the question | Under 1k to 32k and beyond | A caution: our level-2 checks match words literally, so they can't credit a faithful paraphrase |
| [BABILong](https://arxiv.org/abs/2406.10149) (Kuratov et al., NeurIPS 2024) | bAbI reasoning facts hidden in book text | Up to millions of tokens | Hiding key facts in long natural filler |
| [HELMET](https://arxiv.org/abs/2410.02694) (Yen et al., ICLR 2025) | Seven application categories instead of synthetic recall | Up to 128k | Not trusting a synthetic recall score on its own: behaviour probes are the headline metric |
| [Michelangelo](https://arxiv.org/abs/2409.12640) (Vodrahalli et al., Google, 2024) | Latent structure queries, such as the latest state of a list that is edited over a long text | Up to 1M | Asking for the current state after many edits, not a single fact |
| [LongBench v2](https://arxiv.org/abs/2412.15204) (Bai et al., 2024) | Hard multiple-choice questions over real long documents | 8k to 2M words | Forced-choice answers, so grading needs no judge |
| [LongMemEval](https://arxiv.org/abs/2410.10813) (Wu et al., ICLR 2025) | Chat memory: information extraction, multi-session reasoning, temporal reasoning, knowledge updates, abstention; 500 questions | About 115k tokens (S), about 1.5M (M) | Evidence turns inserted among filler chat sessions; knowledge updates; and abstention, which is our "ask first" option |
| [LoCoMo](https://arxiv.org/abs/2402.17753) (Maharana et al., ACL 2024) | Very long conversations: QA, event summaries, multimodal dialogue | About 300 turns, about 9k tokens, up to 35 sessions | Facts that live in shared images and files, not only in text |

What they found, in short: models nearly ace the plain needle test, but most lose a lot on harder tasks well
before their advertised window. In RULER, only about half of 17 models that claim 32k or more held up at 32k.
In NoLiMa, 11 of 13 models fell below half of their short-context score at 32k, and GPT-4o went from 99.3% to
69.7%. LongMemEval reports about a 30% drop for chat assistants and long-context models over sustained chats.

**Why this matters for Crosshand.** It's the reason "just hand over the whole transcript" is not a safe default
even when it fits: a model given 100k tokens doesn't reliably use a rule stated at token 20,000. The scaling
suite measures what's *in* the handover. A behaviour run measures whether the target *uses* it.

## Handoff benchmarks

These are recent (late 2026) and closest to what Crosshand tests.

| Paper | What it tests | How it scales | Finding that matches Crosshand |
|---|---|---|---|
| [When "Must" Becomes "Maybe"](https://arxiv.org/abs/2608.24569) (Sun et al., 2026) | Whether a blocker survives an agent handoff, and whether the next agent still avoids forbidden actions | 1 to 4 handoff hops | Handoffs weaken blockers; with multi-hop compression, 97.2% were deactivated. Restoring the blocker's fields fixed it |
| [Facts Without Rules](https://arxiv.org/abs/2608.29028) (Wang et al., 2026) | Whether the rules on how facts may be used survive a summary, apart from the facts | Word budgets down to 25 words | Facts survive (0.97 to 1.0) while the rules drop to about 0.6; the two barely correlate |
| [HSC-Bench: task takeover across agent handoffs](https://arxiv.org/abs/2610.36523) (Li et al., 2026) | 1,039 tasks: recovering repository evidence and continuing state-dependent work | Recent transcript vs structured state at matched token counts | Structured state helped every receiver recover evidence; some receivers still repeated finished steps |
| [The Handoff Tax](https://arxiv.org/abs/2608.24358) (Ganz et al., AWS, 2026) | Switching a coding agent between a cheap and an expensive model mid-task | Switch points from 5% to 50% of the expected steps | Passing the full trajectory up to the stronger model recovered less than half the quality gap |
| [What Gets Lost in a Handoff?](https://arxiv.org/abs/2612.16320) (Zheng et al., 2026) | Whether a summary written for one question keeps what later questions need | 96 to 256 words, up to 5 handoffs | Summaries tuned to the current question lose what later questions need, at every budget |
| [New Model, Old Habits](https://arxiv.org/abs/2610.19712) (Choi et al., 2026) | Behaviour when the model changes between sessions of an agent task | Swaps at 25%, 50% and 75% of a sequence | The new model picks up the old model's habits from the transcript; summaries reduce that |

**What Crosshand borrowed from them.** Counting rules and blockers apart from plain facts, because they're what
compression drops first. A "rules survive" check separate from a "facts survive" check. Equal token budgets for
every method. A handover hop count is not in Crosshand yet; it's the obvious next axis after length.

## Where Crosshand differs

- **It measures the handover, not the reader.** Levels 1 and 2 check what each method hands over against a
  sealed answer key, with no model, so they're cheap, exact and repeatable. The long-context benchmarks only
  score the final answer.
- **Traps, not recall.** Most scenarios carry one thing that's easy to get wrong: a decision that was reversed,
  an instruction pasted from a web page, a secret, a question the user already answered. A method can recall
  plenty and still fail these.
- **It asks what the user agreed to.** The [agreement track](agreement.md) scores whether a handover says, for
  each thing the assistant suggested or stated, whether the user confirmed it, acted on it, argued about it,
  turned it down or never answered. The memory benchmarks above test whether a fact is remembered, not whether
  it was ever agreed.
- **Leaks count against a method.** Handing over a planted secret or an injected instruction is scored as a
  failure, which none of the benchmarks above measure.
- **Method-agnostic, with references.** Summaries, truncation, PCST and an answer-key ceiling all run through
  the same frame and the same budget.
- **A sealed test split.** The scored test pack is committed by hash and stays private until the first real
  scored run, then is published with its salt. Most public benchmarks are fully public from day one, which
  invites tuning on the test.
- **Smaller.** 45 dev chats, 30 holdout chats, 60 sealed test chats and 160 scaling chats, all generated from
  templates. The big benchmarks above have hundreds to thousands of items and real documents. Crosshand's
  numbers have wider intervals, and the [data card](https://github.com/AK11105/portable-conversation-state-transfer/blob/main/benchmark/DATA_CARD.md)
  lists what the templates can't cover.
