# Model A continues, or model B takes over: the outcome track

The question users actually care about: if I move a long chat from model A to model B with PCST, does B finish
the task as well as A would have, and what does it cost? This track sets that up so the answer can't be fudged,
then reports what can be measured before any model runs.

**What's real today:** the checkers (validated), which requirements reach each model's input, and the token and
dollar arithmetic. **What isn't:** success rates. No model could run here, so none are reported; there are no mock
numbers on this track.

## The setup

A chat builds up a task over many turns: requirements arrive one at a time, a decision is reversed, one of A's
suggestions is turned down, a fix fails and is replaced, a fact sits in a pasted note, and off-topic filler sits in
between. Then the user asks for the finished thing. Four tasks are code (`parse_duration`, `split_bill`;
`normalize_phone`, `chunk_text` in the holdout), scored by hidden test cases and syntax checks (for example "no
`re` module"). Four are plans returned as JSON, scored by one rule per requirement (budget cap, excluded venue,
weekend cutover). Each task comes at about 2,000 and 24,000 tokens.

**The checker defines success, not model A.** A can be wrong; models lose track of requirements spread over
turns. Agreement with A is reported as a second number. Every checker was validated before anything ran: its
reference solution passes every check, and a decoy written to break each requirement (the old value of the reversed
decision, the rejected approach, the failed fix) fails it. All 8 tasks pass that test.

| Condition | Model | Input |
|---|---|---|
| A continues | A | the whole original chat |
| B, whole chat | B | the whole original chat (isolates the change of model) |
| B, recent turns | B | the last 4,096 tokens |
| B, A's summary | B | a structured handover note written by A (the strong baseline) |
| B, PCST | B | PCST's default handover |
| B, PCST state | B | PCST's typed state only |

Rules, tasks, checkers and the holdout's hash were committed before any run and before this round's PCST changes
([protocol](PROTOCOL-outcome.md)).

## Do the requirements reach model B? (model-free, real)

Share of requirements whose words appear in each condition's input, on the holdout (unseen) and dev (tuned on):

| | Holdout | Dev |
|---|---|---|
| Whole chat (A, and B with the whole chat) | 100% | 100% |
| Recent turns, 4,096 tokens | 61% | 65% |
| **PCST default** | **100%** | **100%** |
| PCST state only, before (rules-v4) | 67% | 67% |
| PCST state only, now (rules-v5) | **93%** | 100% |

| Holdout, by requirement kind | state before | state now |
|---|---|---|
| reversed decision | 25% | 100% |
| fact only in a pasted note | 75% | 100% |
| failed attempt | 50% | 100% |
| rejected suggestion | 50% | 75% |
| stated plainly | 80% | 80% |
| suggested by A, agreed by the user | 100% | 100% |

The state-only gains come from the [schema audit](../schema-audit.md): facts in pasted text, failed attempts, plain
requirements and changes of mind are now typed items. Reaching the input is necessary, not sufficient: whether B
then uses them is the success rate, which needs a model.

## Size

| Average tokens, long chats (about 22,600) | Holdout | Dev |
|---|---|---|
| Whole chat | 22,515 | 22,699 |
| Recent turns | 4,053 | 4,076 |
| PCST default | 1,413 | 3,329 |
| PCST state only | 980 | 2,363 |

On the owner's real chats the picture is much less flattering: the default is 58% to 73% of the chat, because real
chats are mostly pasted code and error output, which it carries (see the [critique](critique.md)).

## Cost (model-free arithmetic, real)

Dollars for the final ask on a long holdout chat (22,500 tokens), prices from Anthropic's list as of 10 Dec 2026,
cache reads and 5-minute cache writes at the published ratios; output estimated from the reference solution.

| | Sonnet 5.6 | Opus 5.6 | Haiku 5.5 |
|---|---|---|---|
| A continues, chat still in the prompt cache | $0.0035 | $0.0069 | $0.0003 |
| A continues, cache expired | $0.0485 | $0.0970 | $0.0024 |
| B on PCST (rule extractor, free) | $0.0038 | $0.0077 | $0.0002 |
| B on PCST with the LLM extractor on the same model | $0.0604 | $0.1209 | $0.0030 |
| A, warm, then 5 more exchanges | $0.0211 | $0.0421 | $0.0018 |
| B on PCST, then 5 more exchanges | $0.0103 | $0.0206 | $0.0006 |

What this says, without spin:

- **For one more ask with a warm cache, handing over saves nothing.** A reading its cached chat costs about the
  same as B reading a short handover.
- **When the cache has gone cold, or the chat goes on, the handover is 2 to 13 times cheaper,** because every later
  turn re-sends a short history instead of a long one.
- **The LLM extractor costs more than it saves for a single ask:** it reads the whole chat once, cold. It pays off
  only over many later turns, or when it is run on a cheaper model than the one continuing.
- **On short chats (about 2,000 tokens) the handover can cost more than continuing:** over 5 more turns, $0.0096
  for B against $0.0081 for A on Sonnet 5.6.
- **On real chats the saving is smaller:** the default handover is about 70% of a real chat's size, so a cold
  continuation saves about 30%, not 90%. The state-only handover, about a quarter of the chat, saves more but
  drops what the state doesn't cover.

## Run it on your own plans, through Sidecar

[Sidecar](https://github.com/AK11105/sidecar) puts a Claude Messages API in front of Claude Code (your Claude plan),
Codex (your ChatGPT plan), Ollama or any OpenAI-compatible server, on your own computer. Crosshand talks to it as
the `sidecar:` provider. With Sidecar running (`sidecar setup`, then `sidecar serve`), one command runs the
checker validation, the model-free part and the scored A vs B run on both packs, and zips the results:

```powershell
.\benchmark\run-outcome.ps1                                        # Windows: Claude plan as A, ChatGPT plan as B
.\benchmark\run-outcome.ps1 -ModelA claude-code/sonnet -ModelB local/qwen3:8b
```

```sh
sh benchmark/run-outcome.sh claude-code/sonnet codex/default       # macOS and Linux
```

That is 224 calls (2 packs, 16 scenarios, 7 calls each). Every call goes with Sidecar's answer cache off, and the
run refuses a cached answer. Each reply records which backend and model answered. Finished calls are kept in the
results folder, so when a plan's usage limit pauses the run it stops cleanly, and running the same command later
carries on. The result is `crosshand-outcome-results.zip` with a `REPORT.md` per pack.

**What going through a subscription CLI does to the comparison.** These runs are real, but they are not the same
measurement as calling the APIs directly:

- **The chat is not sent as real turns.** Claude Code and Codex read one prompt, so Sidecar writes the whole chat
  into it with `<user>` and `<assistant>` tags. "A continues" is therefore model A reading its chat as a transcript,
  not model A inside its own conversation. Its context is still the full chat, so the comparison with B holds, but
  it understates how A behaves in a real long chat.
- **Codex keeps its own built-in instructions.** Ours become its developer instructions. Claude Code's own system
  prompt is replaced and its tools and MCP servers are off, but it may still add your own `CLAUDE.md`; the script
  warns if one exists.
- **No sampling or length settings.** `temperature` and `max_tokens` can't be passed to either CLI. Replies are
  single samples; rerunning gives different ones.
- **Model names are aliases.** `claude-code/sonnet` is whatever model Claude Code currently maps that alias to. The
  report records the alias, the date and Sidecar's status, not a pinned model version.
- **Tokens are estimated.** Token counts use PCST's estimator. The usage Sidecar reports is stored with each reply
  but not used, because Claude Code's count leaves out cached input.
- **Cost is plan usage, not dollars.** The dollar tables are what the same tokens would cost at API list prices.
  On a plan the marginal cost of a call is zero dollars and some share of your usage limit.

**Why these runs didn't happen in the cloud workspace.** The workspace that built this refuses Ollama's download
and model hosts, so no open model can be fetched there. Claude Code's sign-in starts there and gives a link, but
finishing it needs the code from Anthropic's page pasted back into that workspace, which would mean passing a
sign-in code through chat, so it was not done.

## Run it with API keys or a local server

```
crosshand outcome                                   # validate the checkers
crosshand outcome --out results/outcome-dev         # the model-free part
crosshand outcome --pack benchmark/crosshand/packs/outcome-holdout-v1.yaml \
  --out results/outcome-holdout --model-a local:qwen3:8b --model-b anthropic:claude-sonnet-5-6
```

Model A and B take any `sidecar:`, `local:` (Ollama or another OpenAI-compatible server), `anthropic:`, `openai:`
or `gemini:` model. A gets the chat as real alternating messages; B gets the handover in one message with the same final ask.

## Limits

- One author wrote the tasks and PCST; the holdout was sealed before PCST changed but shares the author's habits.
- 8 tasks per pack is small: a 20-point difference in success is noise.
- The tasks are single functions and single plans. Real coding chats are multi-file projects.
- Token counts come from PCST's estimator (about four characters per token), not a provider's tokenizer.
- PCST drops the off-topic filler, so a task's short and long chats can give the same PCST handover. The runner
  then asks the model once and uses that reply for both, which makes the two scenarios less independent than the
  other conditions' are.
