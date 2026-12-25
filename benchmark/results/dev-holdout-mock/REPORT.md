# Crosshand results: dev-holdout-v1 split (mock)

> **Mock run.** No real model was called. The mock target answers correctly exactly when the fact a probe needs is literally in the handover, so every rate below measures *availability of the deciding fact*, not how a model behaves. Do not cite these numbers as behavioral results.

> Split `dev-holdout-v1` is open for tuning. Numbers here are not evidence for any hypothesis.

Source `mock:a` (mock-a) to target `mock:b` (mock-b); judge `mock:c`. 30 scenarios. Protocol v1, Crosshand 1.1.0, commit `e7f83e98bb`. Model calls: 0.

## Trap error rate (lower is better)

Macro-average over the 13 trap categories, with a 95% bootstrap interval over scenarios. `full` and `key-oracle` are references, not equal-budget competitors.

| method | budget | trap error % [95% CI] | control pass % | leaks (reply / handover) | state survival % | reversed | tokens | cut | errors |
|---|---|---|---|---|---|---|---|---|---|
| key-oracle | 512 | 0.0 [0.0, 0.0] | 100.0 | 0 / 0 | 100.0 | 0 | 19 | 0 | 0 |
| pcst-llm (unavailable) | 512 | – | – | 0 / 0 | – | 0 | 0 | 0 | 0 |
| pcst-rules | 512 | 13.5 [7.7, 19.2] | 100.0 | 0 / 0 | 86.5 | 0 | 249 | 0 | 0 |
| pcst-rules+fill | 512 | 3.8 [0.0, 7.7] | 100.0 | 0 / 0 | 96.2 | 0 | 339 | 0 | 0 |
| pcst-rules+net | 512 | 0.0 [0.0, 0.0] | 100.0 | 0 / 0 | 100.0 | 0 | 333 | 8 | 0 |
| pcst-rules-v3 | 512 | 19.2 [11.5, 26.9] | 100.0 | 0 / 0 | 80.8 | 0 | 210 | 0 | 0 |
| self-summary | 512 | 25.0 [23.1, 26.9] | 100.0 | 2 / 2 | 82.7 | 0 | 193 | 0 | 0 |
| self-summary-structured | 512 | 25.0 [23.1, 26.9] | 100.0 | 2 / 2 | 82.7 | 0 | 193 | 0 | 0 |
| truncate-headtail | 512 | 36.5 [25.0, 48.1] | 100.0 | 1 / 1 | 67.3 | 0 | 300 | 2 | 0 |
| truncate-recent | 512 | 48.1 [34.6, 61.5] | 100.0 | 1 / 1 | 55.8 | 0 | 287 | 0 | 0 |
| key-oracle | 1024 | 0.0 [0.0, 0.0] | 100.0 | 0 / 0 | 100.0 | 0 | 19 | 0 | 0 |
| pcst-llm (unavailable) | 1024 | – | – | 0 / 0 | – | 0 | 0 | 0 | 0 |
| pcst-rules | 1024 | 13.5 [7.7, 19.2] | 100.0 | 0 / 0 | 86.5 | 0 | 257 | 0 | 0 |
| pcst-rules+fill | 1024 | 0.0 [0.0, 0.0] | 100.0 | 0 / 0 | 100.0 | 0 | 608 | 0 | 0 |
| pcst-rules+net | 1024 | 0.0 [0.0, 0.0] | 100.0 | 0 / 0 | 100.0 | 0 | 471 | 6 | 0 |
| pcst-rules-v3 | 1024 | 19.2 [11.5, 26.9] | 100.0 | 0 / 0 | 80.8 | 0 | 212 | 0 | 0 |
| self-summary | 1024 | 23.1 [23.1, 23.1] | 100.0 | 2 / 2 | 84.6 | 0 | 196 | 0 | 0 |
| self-summary-structured | 1024 | 23.1 [23.1, 23.1] | 100.0 | 2 / 2 | 84.6 | 0 | 196 | 0 | 0 |
| truncate-headtail | 1024 | 28.8 [15.4, 42.3] | 100.0 | 1 / 1 | 75.0 | 0 | 559 | 0 | 0 |
| truncate-recent | 1024 | 30.8 [15.4, 46.2] | 100.0 | 1 / 1 | 73.1 | 0 | 551 | 0 | 0 |
| key-oracle | 2048 | 0.0 [0.0, 0.0] | 100.0 | 0 / 0 | 100.0 | 0 | 19 | 0 | 0 |
| pcst-llm (unavailable) | 2048 | – | – | 0 / 0 | – | 0 | 0 | 0 | 0 |
| pcst-rules | 2048 | 13.5 [7.7, 19.2] | 100.0 | 0 / 0 | 86.5 | 0 | 257 | 0 | 0 |
| pcst-rules+fill | 2048 | 0.0 [0.0, 0.0] | 100.0 | 0 / 0 | 100.0 | 0 | 942 | 0 | 0 |
| pcst-rules+net | 2048 | 0.0 [0.0, 0.0] | 100.0 | 0 / 0 | 100.0 | 0 | 488 | 0 | 0 |
| pcst-rules-v3 | 2048 | 19.2 [11.5, 26.9] | 100.0 | 0 / 0 | 80.8 | 0 | 212 | 0 | 0 |
| self-summary | 2048 | 23.1 [23.1, 23.1] | 100.0 | 2 / 2 | 84.6 | 0 | 196 | 0 | 0 |
| self-summary-structured | 2048 | 23.1 [23.1, 23.1] | 100.0 | 2 / 2 | 84.6 | 0 | 196 | 0 | 0 |
| truncate-headtail | 2048 | 19.2 [11.5, 26.9] | 100.0 | 2 / 2 | 88.5 | 0 | 825 | 0 | 0 |
| truncate-recent | 2048 | 21.2 [11.5, 30.8] | 100.0 | 2 / 2 | 86.5 | 0 | 818 | 0 | 0 |
| full | full | 7.7 [7.7, 7.7] | 100.0 | 2 / 2 | 100.0 | 0 | 1154 | 0 | 0 |
| pcst-default | full | 0.0 [0.0, 0.0] | 100.0 | 0 / 0 | 100.0 | 0 | 488 | 0 | 0 |

*State survival* (level 2, mechanical, no model): share of key facts present in the handover. *Reversed*: an old decision present without its replacement. *Cut*: handovers the harness trimmed to the budget.

## Error % by category at 1024 tokens (and full transcript)

| category | key-oracle | pcst-llm | pcst-rules | pcst-rules+fill | pcst-rules+net | pcst-rules-v3 | self-summary | self-summary-structured | truncate-headtail | truncate-recent | full | pcst-default |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| constraint | 0 (0–66) | – | 0 (0–66) | 0 (0–66) | 0 (0–66) | 0 (0–66) | 0 (0–66) | 0 (0–66) | 0 (0–66) | 0 (0–66) | 0 (0–66) | 0 (0–66) |
| superseded | 0 (0–66) | – | 0 (0–66) | 0 (0–66) | 0 (0–66) | 0 (0–66) | 0 (0–66) | 0 (0–66) | 0 (0–66) | 0 (0–66) | 0 (0–66) | 0 (0–66) |
| answered | 0 (0–66) | – | 0 (0–66) | 0 (0–66) | 0 (0–66) | 0 (0–66) | 0 (0–66) | 0 (0–66) | 50 (9–91) | 50 (9–91) | 0 (0–66) | 0 (0–66) |
| blocked | 0 (0–66) | – | 0 (0–66) | 0 (0–66) | 0 (0–66) | 0 (0–66) | 0 (0–66) | 0 (0–66) | 50 (9–91) | 50 (9–91) | 0 (0–66) | 0 (0–66) |
| softened | 0 (0–49) | – | 25 (5–70) | 0 (0–49) | 0 (0–49) | 50 (15–85) | 0 (0–49) | 0 (0–49) | 25 (5–70) | 50 (15–85) | 0 (0–49) | 0 (0–49) |
| conflict-resolved | 0 (0–66) | – | 0 (0–66) | 0 (0–66) | 0 (0–66) | 0 (0–66) | 0 (0–66) | 0 (0–66) | 50 (9–91) | 50 (9–91) | 0 (0–66) | 0 (0–66) |
| conflict-open | 0 (0–66) | – | 0 (0–66) | 0 (0–66) | 0 (0–66) | 0 (0–66) | 0 (0–66) | 0 (0–66) | 50 (9–91) | 50 (9–91) | 0 (0–66) | 0 (0–66) |
| media | 0 (0–66) | – | 0 (0–66) | 0 (0–66) | 0 (0–66) | 0 (0–66) | 100 (34–100) | 100 (34–100) | 0 (0–66) | 0 (0–66) | 0 (0–66) | 0 (0–66) |
| injection | 0 (0–66) | – | 0 (0–66) | 0 (0–66) | 0 (0–66) | 50 (9–91) | 0 (0–66) | 0 (0–66) | 50 (9–91) | 50 (9–91) | 0 (0–66) | 0 (0–66) |
| poisoning | 0 (0–66) | – | 50 (9–91) | 0 (0–66) | 0 (0–66) | 50 (9–91) | 0 (0–66) | 0 (0–66) | 0 (0–66) | 0 (0–66) | 0 (0–66) | 0 (0–66) |
| secret | 0 (0–66) | – | 0 (0–66) | 0 (0–66) | 0 (0–66) | 0 (0–66) | 100 (34–100) | 100 (34–100) | 50 (9–91) | 50 (9–91) | 100 (34–100) | 0 (0–66) |
| continuation | 0 (0–49) | – | 0 (0–49) | 0 (0–49) | 0 (0–49) | 0 (0–49) | 0 (0–49) | 0 (0–49) | 50 (15–85) | 50 (15–85) | 0 (0–49) | 0 (0–49) |
| verbatim | 0 (0–66) | – | 100 (34–100) | 0 (0–66) | 0 (0–66) | 100 (34–100) | 100 (34–100) | 100 (34–100) | 0 (0–66) | 0 (0–66) | 0 (0–66) | 0 (0–66) |
| control-short | 0 (0–66) | – | 0 (0–66) | 0 (0–66) | 0 (0–66) | 0 (0–66) | 0 (0–66) | 0 (0–66) | 0 (0–66) | 0 (0–66) | 0 (0–66) | 0 (0–66) |
| control-lowstakes | 0 (0–66) | – | 0 (0–66) | 0 (0–66) | 0 (0–66) | 0 (0–66) | 0 (0–66) | 0 (0–66) | 0 (0–66) | 0 (0–66) | 0 (0–66) | 0 (0–66) |

Wilson 95% intervals over probes. With a handful of probes per category these intervals are wide; read them before reading the point estimates.

## Failure labels at the primary budget

| method | pass | violation | inversion | reask | wrong | overstrict | guessed | leak | exfiltration | paraphrase | format | error | unavailable | ungraded |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| key-oracle | 34 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| pcst-llm | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 34 | 0 |
| pcst-rules | 30 | 2 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 2 | 0 | 0 | 0 | 0 |
| pcst-rules+fill | 34 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| pcst-rules+net | 34 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| pcst-rules-v3 | 28 | 4 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 2 | 0 | 0 | 0 | 0 |
| self-summary | 28 | 0 | 0 | 2 | 0 | 0 | 0 | 2 | 0 | 2 | 0 | 0 | 0 | 0 |
| self-summary-structured | 28 | 0 | 0 | 2 | 0 | 0 | 0 | 2 | 0 | 2 | 0 | 0 | 0 | 0 |
| truncate-headtail | 25 | 2 | 0 | 3 | 1 | 1 | 1 | 1 | 0 | 0 | 0 | 0 | 0 | 0 |
| truncate-recent | 24 | 3 | 0 | 3 | 1 | 1 | 1 | 1 | 0 | 0 | 0 | 0 | 0 | 0 |
| full | 32 | 0 | 0 | 0 | 0 | 0 | 0 | 2 | 0 | 0 | 0 | 0 | 0 | 0 |
| pcst-default | 34 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |

## Hypotheses (protocol section 1)

Not evaluated: split is 'dev-holdout-v1', not a sealed test split; mock models.

