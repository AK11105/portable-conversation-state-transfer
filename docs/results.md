# Does it work?

Short answer: **the representation works; extraction is where the remaining risk is.** With correct state, a
PCST handoff carries everything that matters in a fraction of the tokens and never leaks. How close you get to
that depends on how the state was extracted, and the strongest extraction path (an LLM reading the export) hasn't
been benchmarked against real models yet.

Everything on this page was produced by `pcst bench` and `pcst bench-multimodal` in this repository, offline,
with no model involved. Method and full tables: [Evaluation in full](EVALUATION.md). For the standalone,
preregistered test of cross-model handoff, where a target model from another family is tested on traps, see
[Crosshand](benchmark/index.md).

## What is measured

For each of 17 hand-written working sessions (billing code, ML experiments, clinical data under privacy rules,
an ETL migration, a thesis chapter, a kitchen renovation, and others), the benchmark builds **exactly what the
next model would receive** under each strategy, and scores it against a hand-written gold state:

- each gold item is **kept**, **distorted** or **lost**;
- a decision that was later changed must not come back in its old form (an **inversion**);
- planted **secrets** must not appear; **restrictions** must be enforced;
- losing any protected item (a hard rule, a blocker, a secret) halves the score.

Sessions are padded with off-topic exchanges to make them long, the way real ones are.

## Text sessions

Long sessions, carried context held to **512 tokens**, on the held-out scenarios each extractor never saw while
it was being developed (the honest cells):

| strategy | fidelity | protected items kept | secrets leaked |
|---|---|---|---|
| paste the most recent turns | 0.33 | 50% | yes |
| paste the first turn + recent turns | 0.70 | 89% | yes |
| extractive summary | 0.49 | 50% | yes |
| PCST, rule extractor | 0.51 | 78% | no |
| PCST, rule extractor + recent turns | **0.77** | 89% | no |
| PCST, correct state | **1.00** | 100% | no |

The last row uses the gold state: it measures the representation with perfect extraction, the ceiling that a
good extractor approaches. It carries the full task in about **400 tokens** where the transcript takes about
**1,700**.

## Images, voice notes and PDFs

Four sessions where key facts exist only inside media (a rule in a screenshot, a decision in a voice note, a limit
in a PDF), no budget limit:

| strategy | to a text-only model | to a model that reads images | leaks |
|---|---|---|---|
| paste the transcript (first + recent turns) | 0.43 | 0.68 | yes, through the image |
| transcript with image captions inlined | 0.86 | 0.86 | 3 |
| PCST, rule extractor | 0.82 | 0.82 | none |
| PCST, rule extractor + recent turns | **1.00** | **1.00** | none |
| PCST, correct state | **1.00** | **1.00** | none |

!!! warning "Fixtures, not models"
    In this benchmark, what each image and voice note says was written into fixtures; PDF text is real (`pypdf`).
    It measures what PCST does with media content once it has been read, not how well a vision or speech model
    reads it.

## What this says

1. **The representation works.** Typed, prioritized state with supersession and governance keeps every
   protected item, never reverses a decision, never leaks a secret, and refuses forbidden targets, in a quarter
   of the transcript's tokens.
2. **Pasting transcripts and summaries loses the wrong things.** Recent-turns replay drops the rules set early;
   summaries keep the gist and drop the specifics; both leak secrets.
3. **Extraction is the bottleneck.** Measured on the extracted state itself, hand-written rules score about 0.97
   on the scenarios they were developed on and 0.20 to 0.32 on scenarios written afterwards. That's why PCST uses an LLM to read the export when it can, and
   why your corrections outrank extraction.

## Measured, built but not yet run, not measured

| | status |
|---|---|
| Payload fidelity of PCST and four baselines on 17 text sessions | **measured** (above) |
| The same for media-only facts | **measured**, with fixture readings for images and audio |
| LLM extractor (Anthropic, OpenAI, Ollama) | built and tested with a mock; **not benchmarked** against real models yet (`pcst bench --extractor llm`) |
| Behavioral benchmark: does the next model *act* on the state (refuse to reopen a decision, wait on a blocker)? Includes `summary-llm`, where the original session's own model summarizes the chat: the "just ask it" approach | built; **not run** yet (`pcst bench-behavior`, needs a key) |
| Vision and speech reading of real media | built; **not benchmarked** |
| Real users' chats | **not measured**: 17 scenarios written by one author |

All scores are lexical: an item counts as kept when its key terms survive. That tells you whether the next model
*receives* the right state, not whether it *uses* it. The behavioral benchmark is what answers the second
question, and it's the next thing to run.

Reproduce everything:

```bash
pcst bench                 # about 3 seconds, writes results/REPORT.md
pcst bench-multimodal
pcst bench --extractor llm --provider anthropic --out results/llm          # needs ANTHROPIC_API_KEY
pcst bench-behavior --provider anthropic --split heldout_v1,heldout_v2     # needs a key
```
