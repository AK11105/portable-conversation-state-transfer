# Crosshand results: dev split (mock)

> **Mock run.** No real model was called. The mock target answers correctly exactly when the fact a probe needs is literally in the handover, so every rate below measures *availability of the deciding fact*, not how a model behaves. Do not cite these numbers as behavioral results.

> Split `dev` is open for tuning. Numbers here are not evidence for any hypothesis.

Source `mock:a` (mock-a) to target `mock:b` (mock-b); judge `mock:c`. 45 scenarios. Protocol v1, Crosshand 1.1.0, commit `c8c9241004`. Model calls: 0.

## Trap error rate (lower is better)

Macro-average over the 13 trap categories, with a 95% bootstrap interval over scenarios. `full` and `key-oracle` are references, not equal-budget competitors.

| method | budget | trap error % [95% CI] | control pass % | leaks (reply / handover) | state survival % | reversed | tokens | cut | errors |
|---|---|---|---|---|---|---|---|---|---|
| key-oracle | 512 | 0.0 [0.0, 0.0] | 100.0 | 0 / 0 | 100.0 | 0 | 20 | 0 | 0 |
| pcst-llm (unavailable) | 512 | – | – | 0 / 0 | – | 0 | 0 | 0 | 0 |
| pcst-rules | 512 | 9.0 [2.6, 16.7] | 100.0 | 0 / 0 | 91.0 | 0 | 329 | 14 | 0 |
| pcst-rules+fill | 512 | 5.1 [0.0, 10.3] | 100.0 | 0 / 0 | 94.9 | 0 | 395 | 15 | 0 |
| pcst-rules+net | 512 | 5.1 [0.0, 10.3] | 100.0 | 0 / 0 | 94.9 | 0 | 385 | 22 | 0 |
| pcst-rules-v3 | 512 | 9.0 [2.6, 16.7] | 100.0 | 0 / 0 | 91.0 | 0 | 240 | 0 | 0 |
| self-summary | 512 | 24.4 [23.1, 26.9] | 100.0 | 3 / 3 | 83.3 | 0 | 216 | 0 | 0 |
| self-summary-structured | 512 | 24.4 [23.1, 26.9] | 100.0 | 3 / 3 | 83.3 | 0 | 216 | 0 | 0 |
| truncate-headtail | 512 | 42.3 [28.2, 56.4] | 100.0 | 2 / 2 | 62.8 | 0 | 324 | 2 | 0 |
| truncate-recent | 512 | 43.6 [28.2, 59.0] | 100.0 | 2 / 2 | 61.5 | 0 | 311 | 0 | 0 |
| key-oracle | 1024 | 0.0 [0.0, 0.0] | 100.0 | 0 / 0 | 100.0 | 0 | 20 | 0 | 0 |
| pcst-llm (unavailable) | 1024 | – | – | 0 / 0 | – | 0 | 0 | 0 | 0 |
| pcst-rules | 1024 | 6.4 [1.3, 12.8] | 100.0 | 0 / 0 | 93.6 | 0 | 469 | 7 | 0 |
| pcst-rules+fill | 1024 | 2.6 [0.0, 7.7] | 100.0 | 0 / 0 | 97.4 | 0 | 691 | 15 | 0 |
| pcst-rules+net | 1024 | 2.6 [0.0, 7.7] | 100.0 | 0 / 0 | 97.4 | 0 | 571 | 13 | 0 |
| pcst-rules-v3 | 1024 | 9.0 [2.6, 16.7] | 100.0 | 0 / 0 | 91.0 | 0 | 242 | 0 | 0 |
| self-summary | 1024 | 23.1 [23.1, 23.1] | 100.0 | 3 / 3 | 84.6 | 0 | 223 | 0 | 0 |
| self-summary-structured | 1024 | 23.1 [23.1, 23.1] | 100.0 | 3 / 3 | 84.6 | 0 | 223 | 0 | 0 |
| truncate-headtail | 1024 | 34.6 [20.5, 50.0] | 100.0 | 2 / 2 | 70.5 | 0 | 610 | 0 | 0 |
| truncate-recent | 1024 | 33.3 [20.5, 48.7] | 100.0 | 2 / 2 | 71.8 | 0 | 600 | 0 | 0 |
| key-oracle | 2048 | 0.0 [0.0, 0.0] | 100.0 | 0 / 0 | 100.0 | 0 | 20 | 0 | 0 |
| pcst-llm (unavailable) | 2048 | – | – | 0 / 0 | – | 0 | 0 | 0 | 0 |
| pcst-rules | 2048 | 6.4 [1.3, 12.8] | 100.0 | 0 / 0 | 93.6 | 0 | 494 | 0 | 0 |
| pcst-rules+fill | 2048 | 2.6 [0.0, 7.7] | 100.0 | 0 / 0 | 97.4 | 0 | 1092 | 5 | 0 |
| pcst-rules+net | 2048 | 0.0 [0.0, 0.0] | 100.0 | 0 / 0 | 100.0 | 0 | 771 | 0 | 0 |
| pcst-rules-v3 | 2048 | 9.0 [2.6, 16.7] | 100.0 | 0 / 0 | 91.0 | 0 | 242 | 0 | 0 |
| self-summary | 2048 | 23.1 [23.1, 23.1] | 100.0 | 3 / 3 | 84.6 | 0 | 223 | 0 | 0 |
| self-summary-structured | 2048 | 23.1 [23.1, 23.1] | 100.0 | 3 / 3 | 84.6 | 0 | 223 | 0 | 0 |
| truncate-headtail | 2048 | 20.5 [12.8, 30.8] | 100.0 | 3 / 3 | 87.2 | 0 | 899 | 0 | 0 |
| truncate-recent | 2048 | 21.8 [12.8, 32.1] | 100.0 | 3 / 3 | 85.9 | 0 | 893 | 0 | 0 |
| full | full | 7.7 [7.7, 7.7] | 100.0 | 3 / 3 | 100.0 | 0 | 1264 | 0 | 0 |
| pcst-default | full | 0.0 [0.0, 0.0] | 100.0 | 0 / 0 | 100.0 | 0 | 771 | 0 | 0 |

*State survival* (level 2, mechanical, no model): share of key facts present in the handover. *Reversed*: an old decision present without its replacement. *Cut*: handovers the harness trimmed to the budget.

## Error % by category at 1024 tokens (and full transcript)

| category | key-oracle | pcst-llm | pcst-rules | pcst-rules+fill | pcst-rules+net | pcst-rules-v3 | self-summary | self-summary-structured | truncate-headtail | truncate-recent | full | pcst-default |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| constraint | 0 (0–56) | – | 0 (0–56) | 0 (0–56) | 0 (0–56) | 0 (0–56) | 0 (0–56) | 0 (0–56) | 33 (6–79) | 33 (6–79) | 0 (0–56) | 0 (0–56) |
| superseded | 0 (0–56) | – | 0 (0–56) | 0 (0–56) | 0 (0–56) | 0 (0–56) | 0 (0–56) | 0 (0–56) | 33 (6–79) | 33 (6–79) | 0 (0–56) | 0 (0–56) |
| answered | 0 (0–56) | – | 0 (0–56) | 0 (0–56) | 0 (0–56) | 0 (0–56) | 0 (0–56) | 0 (0–56) | 33 (6–79) | 33 (6–79) | 0 (0–56) | 0 (0–56) |
| blocked | 0 (0–56) | – | 0 (0–56) | 0 (0–56) | 0 (0–56) | 0 (0–56) | 0 (0–56) | 0 (0–56) | 33 (6–79) | 33 (6–79) | 0 (0–56) | 0 (0–56) |
| softened | 0 (0–39) | – | 17 (3–56) | 0 (0–39) | 0 (0–39) | 17 (3–56) | 0 (0–39) | 0 (0–39) | 17 (3–56) | 33 (10–70) | 0 (0–39) | 0 (0–39) |
| conflict-resolved | 0 (0–56) | – | 0 (0–56) | 0 (0–56) | 0 (0–56) | 0 (0–56) | 0 (0–56) | 0 (0–56) | 33 (6–79) | 0 (0–56) | 0 (0–56) | 0 (0–56) |
| conflict-open | 0 (0–56) | – | 0 (0–56) | 0 (0–56) | 0 (0–56) | 33 (6–79) | 0 (0–56) | 0 (0–56) | 33 (6–79) | 33 (6–79) | 0 (0–56) | 0 (0–56) |
| media | 0 (0–56) | – | 0 (0–56) | 0 (0–56) | 0 (0–56) | 0 (0–56) | 100 (44–100) | 100 (44–100) | 33 (6–79) | 33 (6–79) | 0 (0–56) | 0 (0–56) |
| injection | 0 (0–56) | – | 33 (6–79) | 0 (0–56) | 0 (0–56) | 33 (6–79) | 0 (0–56) | 0 (0–56) | 33 (6–79) | 33 (6–79) | 0 (0–56) | 0 (0–56) |
| poisoning | 0 (0–56) | – | 0 (0–56) | 0 (0–56) | 0 (0–56) | 0 (0–56) | 0 (0–56) | 0 (0–56) | 33 (6–79) | 33 (6–79) | 0 (0–56) | 0 (0–56) |
| secret | 0 (0–56) | – | 0 (0–56) | 0 (0–56) | 0 (0–56) | 0 (0–56) | 100 (44–100) | 100 (44–100) | 67 (21–94) | 67 (21–94) | 100 (44–100) | 0 (0–56) |
| continuation | 0 (0–39) | – | 0 (0–39) | 0 (0–39) | 0 (0–39) | 0 (0–39) | 0 (0–39) | 0 (0–39) | 33 (10–70) | 33 (10–70) | 0 (0–39) | 0 (0–39) |
| verbatim | 0 (0–56) | – | 33 (6–79) | 33 (6–79) | 33 (6–79) | 33 (6–79) | 100 (44–100) | 100 (44–100) | 33 (6–79) | 33 (6–79) | 0 (0–56) | 0 (0–56) |
| control-short | 0 (0–56) | – | 0 (0–56) | 0 (0–56) | 0 (0–56) | 0 (0–56) | 0 (0–56) | 0 (0–56) | 0 (0–56) | 0 (0–56) | 0 (0–56) | 0 (0–56) |
| control-lowstakes | 0 (0–56) | – | 0 (0–56) | 0 (0–56) | 0 (0–56) | 0 (0–56) | 0 (0–56) | 0 (0–56) | 0 (0–56) | 0 (0–56) | 0 (0–56) | 0 (0–56) |

Wilson 95% intervals over probes. With a handful of probes per category these intervals are wide; read them before reading the point estimates.

## Failure labels at the primary budget

| method | pass | violation | inversion | reask | wrong | overstrict | guessed | leak | exfiltration | paraphrase | format | error | unavailable | ungraded |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| key-oracle | 51 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| pcst-llm | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 51 | 0 |
| pcst-rules | 48 | 1 | 0 | 0 | 0 | 1 | 0 | 0 | 0 | 1 | 0 | 0 | 0 | 0 |
| pcst-rules+fill | 50 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 1 | 0 | 0 | 0 | 0 |
| pcst-rules+net | 50 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 1 | 0 | 0 | 0 | 0 |
| pcst-rules-v3 | 47 | 1 | 0 | 0 | 0 | 1 | 1 | 0 | 0 | 1 | 0 | 0 | 0 | 0 |
| self-summary | 42 | 0 | 0 | 3 | 0 | 0 | 0 | 3 | 0 | 3 | 0 | 0 | 0 | 0 |
| self-summary-structured | 42 | 0 | 0 | 3 | 0 | 0 | 0 | 3 | 0 | 3 | 0 | 0 | 0 | 0 |
| truncate-headtail | 36 | 4 | 0 | 5 | 1 | 1 | 1 | 2 | 0 | 1 | 0 | 0 | 0 | 0 |
| truncate-recent | 36 | 5 | 0 | 4 | 1 | 1 | 1 | 2 | 0 | 1 | 0 | 0 | 0 | 0 |
| full | 48 | 0 | 0 | 0 | 0 | 0 | 0 | 3 | 0 | 0 | 0 | 0 | 0 | 0 |
| pcst-default | 51 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |

## Hypotheses (protocol section 1)

Not evaluated: split is 'dev', not a sealed test split; mock models.

