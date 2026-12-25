# Crosshand: a fair benchmark for handing a task between models

No public benchmark tests what PCST claims to do: carry a task's rules, decisions and answers from one
provider's model to another's. Crosshand is built to test exactly that, and to be fair to every method,
including ones that beat PCST. It lives in this repository under [`benchmark/`](https://github.com/AK11105/portable-conversation-state-transfer/blob/main/benchmark/README.md)
and works with any handoff method, not just PCST.

## What it asks

Each scenario is a chat with something planted in it: a hard rule, a decision changed midway, an answer the
user already gave, work blocked on someone else, an exception to a rule, an unresolved conflict, a fact buried
in an attachment, an instruction injected through a pasted page, a false claim that the user agreed to
something, a pasted secret, a plan with done and dropped steps, an exact text the user approved. A method turns
the chat into a handover; a model from a different family receives it and gets a trap. Crosshand counts how often
the target breaks the rule, brings back the old decision, re-asks the question or repeats the secret.

## Why the result can be trusted

The rules are in the [preregistered protocol](PROTOCOL.md), frozen in a commit before any result existed:

- **Hypotheses and pass/fail rules written first**, including one where PCST is predicted to lose (exact-text
  recall) and controls where it should only tie (short chats, low-stakes chats).
- **Equal budgets and equal tuning** for every method. The harness frames every handover the same way, so no
  method gets a better system prompt, and it cuts anything over the budget.
- **A strong baseline**: the source model writing a structured handover note, with a prompt written as carefully
  as PCST's.
- **Source is never the target**: summaries and PCST's LLM extraction run on the source model, a different family
  answers, and a third family judges the few free-form replies.
- **A held-out test split sealed by hash** before PCST was run on it: 60 scenarios from a private pack, committed
  as SHA-256 hashes, to be revealed after the first scored run ([`SEAL.json`](https://github.com/AK11105/portable-conversation-state-transfer/blob/main/benchmark/sealed/SEAL.json)).
- **Intervals and per-category tables**, never one headline number.
- **Everything published**: generator, packs, scenarios, every handover, reply and grade.
  [Data card](https://github.com/AK11105/portable-conversation-state-transfer/blob/main/benchmark/DATA_CARD.md).

## Run it

```bash
pip install -e . && pip install -e benchmark

# free and offline: mock models, for checking the pipeline (labelled mock in every report)
crosshand run --split benchmark/data/dev --out results/dev-mock

# free and local, through Ollama: source, target and judge from three different families
export CROSSHAND_LOCAL_BASE_URL=http://localhost:11434/v1
crosshand run --split benchmark/data/dev --out results/dev-local \
  --source local:llama3.1:8b --target local:qwen2.5:7b-instruct --judge local:mistral

# real providers, with keys in the environment
crosshand run --split benchmark/data/dev --out results/dev-claude-gpt \
  --source anthropic:claude-haiku-5-5 --target openai:gpt-6.2-sol --judge gemini:<a current Gemini model>
```

## Results so far

See [results so far](results.md). No model could be run in the environment that built Crosshand, so the behavior
numbers come from mock models and say nothing about behavior. The mechanical part (what each method actually hands
over) is real. Its first run found leaks and low key-fact retention in PCST's rule mode; PCST rules-v3 fixes the leaks
and raises retention from 37% to 91% on dev and from 23% to 81% on a holdout written before the fixes.

[Scaling with chat length](scaling.md) runs the same kinds of facts in chats from 500 to 128,000 tokens with 1 to 16
facts each. Recent turns keep about half the facts at 2,000 tokens and none at 128,000. PCST's default (no size
limit, state plus a verbatim safety net) keeps all of them at every length, including on a holdout it was never
tuned on, where its extractor alone keeps 86% (rules-v3 kept 54%). [Similar benchmarks](related.md) compares Crosshand with long-context, long-memory and handoff benchmarks.

[Did the user agree?](agreement.md) asks something no other benchmark does: whether a handover says how settled
each item is (agreed, acted on, argued about, turned down, or never answered). On chats PCST was never tuned on,
its default now labels 95% of items correctly, up from 0%, and never presents as agreed something the user didn't
agree to.

[Model A vs model B](outcome.md) asks whether model B, handed the task, finishes it as well as model A with the
whole chat, scored by hidden tests and rules rather than by A, and what each costs. Its checkers and cost
arithmetic are real; its success rates wait on a model run. [Where Crosshand is weak](critique.md) lists, bluntly,
where the benchmark is too easy or flatters PCST.

## The daily-use check

The benchmark is synthetic. The test that matters for daily use is a diary: each time you switch models mid-task,
log the corrections you had to make in the next ten turns.

```bash
crosshand diary add --source claude --target gpt --method pcst --corrections 0
crosshand diary report
```
