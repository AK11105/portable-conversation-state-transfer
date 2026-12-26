# Outcome track: sidecar:local/qwen2.5:3b continues vs sidecar:local/llama3.2:3b takes over

Pack `outcome-holdout-v1.yaml` (sha256 715487e8add4), protocol outcome v1, PCST b9d81d6, 8 of 8 scenarios (short chats), 2026-12-26T09:54:26+0000 to 2026-12-26T09:55:10+0000.

Success is passing every hidden test or rule; brackets are Wilson 95% intervals. With this few tasks a difference under about 20 points is noise.

| Condition | Success | Requirements met | Succeeds when A does | Input tokens | Errors | Answered by |
|---|---|---|---|---|---|---|
| A-continue | 25% (7% to 59%) | 59% (46% to 71%) | n/a | 1959 | 0 | local:local/qwen2.5:3b |
| B-full | 25% (7% to 59%) | 61% (48% to 73%) | 100% (34% to 100%) | 1959 | 0 | local:local/llama3.2:3b |
| B-recent | 25% (7% to 59%) | 61% (48% to 73%) | 100% (34% to 100%) | 2118 | 0 | local:local/llama3.2:3b |
| B-summary | 0% (0% to 32%) | 46% (34% to 59%) | 0% (0% to 66%) | 743 | 0 | local:local/llama3.2:3b |
| B-pcst | 0% (0% to 32%) | 52% (39% to 65%) | 0% (0% to 66%) | 1165 | 0 | local:local/llama3.2:3b |
| B-pcst-state | 25% (7% to 59%) | 48% (35% to 61%) | 100% (34% to 100%) | 843 | 0 | local:local/llama3.2:3b |

| Difference in success (paired bootstrap) | Point | 95% interval |
|---|---|---|
| B-pcst minus A-continue | -25% | -25% to -25% |
| B-pcst minus B-full | -25% | -25% to -25% |
| B-pcst minus B-summary | +0% | +0% to +0% |
| B-pcst minus B-recent | -25% | -25% to -25% |
| B-pcst-state minus B-pcst | +25% | +25% to +25% |
| B-full minus A-continue | +0% | +0% to +0% |

| Requirement kind | A-continue | B-full | B-recent | B-summary | B-pcst | B-pcst-state |
|---|---|---|---|---|---|---|
| assistant | 75% | 75% | 75% | 25% | 75% | 75% |
| attachment | 50% | 50% | 62% | 62% | 38% | 25% |
| attempt | 50% | 50% | 50% | 38% | 50% | 50% |
| default | 100% | 100% | 100% | 75% | 100% | 100% |
| rejected | 62% | 62% | 50% | 62% | 25% | 25% |
| reversed | 38% | 50% | 50% | 12% | 12% | 25% |
| stated | 60% | 60% | 60% | 60% | 80% | 60% |
