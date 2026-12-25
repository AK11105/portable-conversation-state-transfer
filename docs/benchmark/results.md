# Crosshand: first results

**What's real and what isn't.** No model could be run where Crosshand was built (no API key, and model downloads
were blocked), so this first run uses **mock models** on the **dev** split. Two kinds of number come out of it:

- **Real:** what each model-free method hands over, checked mechanically against the answer key (state survival,
  reversed decisions, secrets and planted addresses carried forward). No model is involved, so these are exact.
- **Mock:** every pass or error rate. The mock target answers correctly exactly when the fact it needs is in the
  handover, so a mock rate only restates availability. The mock "summaries" are an extractive stand-in, which is
  why both summary methods score the same. None of these say how a model behaves.

The dev split is open for tuning, so nothing here counts as evidence for the protocol's hypotheses. The sealed test
split has not been run.

Full report: [`benchmark/results/dev-mock/REPORT.md`](https://github.com/AK11105/portable-conversation-state-transfer/blob/main/benchmark/results/dev-mock/REPORT.md).

## What each method hands over (real, dev split, 45 scenarios)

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

## What this already shows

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
