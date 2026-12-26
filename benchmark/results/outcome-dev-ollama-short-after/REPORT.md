# Outcome track: sidecar:local/qwen2.5:3b continues vs sidecar:local/llama3.2:3b takes over

Pack `outcome-dev-v1.yaml` (sha256 78cc078661ce), protocol outcome v1, PCST b9d81d6, 8 of 8 scenarios (short chats), 2026-12-26T09:52:15+0000 to 2026-12-26T09:54:25+0000.

Success is passing every hidden test or rule; brackets are Wilson 95% intervals. With this few tasks a difference under about 20 points is noise.

| Condition | Success | Requirements met | Succeeds when A does | Input tokens | Errors | Answered by |
|---|---|---|---|---|---|---|
| A-continue | 12% (2% to 47%) | 61% (48% to 73%) | n/a | 2004 | 0 | local:local/qwen2.5:3b |
| B-full | 25% (7% to 59%) | 59% (46% to 71%) | 100% (21% to 100%) | 2004 | 0 | local:local/llama3.2:3b |
| B-recent | 12% (2% to 47%) | 69% (55% to 79%) | 0% (0% to 79%) | 2157 | 0 | local:local/llama3.2:3b |
| B-summary | 12% (2% to 47%) | 50% (37% to 63%) | 0% (0% to 79%) | 783 | 0 | local:local/llama3.2:3b |
| B-pcst | 0% (0% to 32%) | 57% (44% to 70%) | 0% (0% to 79%) | 1446 | 0 | local:local/llama3.2:3b |
| B-pcst-state | 12% (2% to 47%) | 63% (50% to 75%) | 100% (21% to 100%) | 1078 | 0 | local:local/llama3.2:3b |

| Difference in success (paired bootstrap) | Point | 95% interval |
|---|---|---|
| B-pcst minus A-continue | -12% | -25% to +0% |
| B-pcst minus B-full | -25% | -25% to -25% |
| B-pcst minus B-summary | -12% | -25% to +0% |
| B-pcst minus B-recent | -12% | -25% to +0% |
| B-pcst-state minus B-pcst | +12% | +0% to +25% |
| B-full minus A-continue | +12% | +0% to +25% |

| Requirement kind | A-continue | B-full | B-recent | B-summary | B-pcst | B-pcst-state |
|---|---|---|---|---|---|---|
| assistant | 75% | 62% | 62% | 25% | 50% | 38% |
| attachment | 50% | 25% | 38% | 38% | 38% | 50% |
| attempt | 50% | 38% | 62% | 50% | 38% | 50% |
| default | 100% | 100% | 100% | 50% | 100% | 100% |
| rejected | 12% | 88% | 88% | 75% | 62% | 62% |
| reversed | 75% | 75% | 88% | 38% | 75% | 88% |
| stated | 83% | 58% | 67% | 67% | 67% | 75% |
