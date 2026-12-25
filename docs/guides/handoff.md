# Continue in another model

```bash
pcst handoff SESSION --to claude|chatgpt|gemini|local|generic [--copy] [--out FILE] [-b TOKENS] [--fill on|off]
```

A handoff is one block of text you paste as the **first message** of a new chat. It holds the task's state,
ordered so the things that must not be lost come first, and then, word for word, everything from the
conversation that the state doesn't already cover. By default there is no size limit, so nothing you said is
lost.

```bash
pcst handoff pricing --to chatgpt --copy
Copied to clipboard (pbcopy): 612 tokens for chatgpt. Paste it as the first message of a new chat.
```

## Targets

| `--to` | format | for |
|---|---|---|
| `claude` | state inside a `<task_state>` block, which Claude models follow closely | claude.ai, Claude apps |
| `chatgpt` | markdown sections | chatgpt.com, ChatGPT apps |
| `gemini` | markdown sections | gemini.google.com |
| `local` | short, compact text | small models in Ollama, LM Studio, llama.cpp |
| `generic` | markdown | anything else |

The default target is set by `pcst init --target` (Claude unless you change it).

## What's in it

1. A short opening that tells the model to treat the state as authoritative: follow every hard rule, don't
   reopen settled decisions or suggest what was ruled out, and say what blocked work is waiting on instead of
   doing it.
2. The state, by section: goals, hard constraints, progress (`[done]`, `[in progress]`, `[to do]`, `[BLOCKED]`),
   open questions (marked blocking, with who they wait on), settled decisions with what was ruled out,
   dependencies, preferences, capability assumptions, files and media. Items carry a tag saying how settled
   they are (next section), and the assistant's suggestions that you never answered get a section of their own,
   last, so nothing it told you is dropped and none of it reads as agreed.
3. The safety net (`--fill on`, the default): everything from the conversation that the state doesn't already
   cover, word for word and in order, with secrets scrubbed. That's every message of yours with anything the
   state missed, the text of every attachment, and the assistant replies you built on: a draft you approved, the
   reply to something you asked it to write, a question you answered, status lines ("done", "blocked"), and its
   last reply. Its other explanations, and its replies to off-topic asides, are left out. Exact repeats appear
   once, marked with how many times you said them.
4. A closing line asking for a two-line status first, so you can check the model understood before it starts.

The section order depends on the purpose of the transfer (`--intent`). `SESSION_RESUME` (the default) puts
progress and open questions right after the goals and rules; `PROVIDER_MIGRATION` brings decisions and capability
assumptions forward; `AGENT_HANDOFF` brings dependencies forward; `COMPLIANCE_ESCALATION` leads with constraints.

## How settled each item is

Your own words carry no tag. Everything else does:

| tag | means | the next model is told |
|---|---|---|
| `[confirmed]` | you said yes to it, perhaps after arguing about it | treat it as settled |
| `[accepted by use]` | you never said yes but acted on it ("I set up the alert in Grafana") | treat it as settled |
| `[contested]` | you pushed back and it was never settled; both sides' last words are attached | ask you before relying on it |
| `[unconfirmed]` | the assistant suggested or stated it and you never answered | ask you before relying on it |
| `[rejected]` | you turned it down | never propose it again |

Moving on to something else is not a yes, and neither is a passing "okay" before a new question. The turn that
decided each status is kept as evidence (`pcst state` and the web app show it).

### Check what was never settled

```bash
pcst review my-task                     # the few unsettled items that matter most; y, n or Enter for each
pcst handoff my-task --review --copy    # the same check first, then the handoff
pcst review my-task -a d12=yes -a d14=no
```

Argued-over items come first, then the assistant's suggestions, then its answers and facts. A yes makes an item
`[confirmed]`, a no makes it `[rejected]`, and a skipped one travels as `[unconfirmed]`. Your answers are saved
as a new version and survive later updates to the session. The web app shows the same check above the handoff.

## Size limit (optional)

There is none by default: every fact goes. Some targets have a small context window, so you can set one with
`-b TOKENS` (or `default_budget` in the config; `0` means no limit; the fixed opening and closing lines are
extra). With a limit, items are packed in order of importance:

1. **Protected** items always go in: hard constraints, blocking questions, blocked steps, restrictions, and the
   files those facts were read from. If they alone exceed the budget, the handoff goes over rather than drop one.
2. **High value**: goals, current decisions, recent progress, dependencies.
3. **Opportunistic**: preferences, older progress, background, and, last of these, the assistant's suggestions
   and answers that you never responded to.
4. Then the safety net's pieces that fit: your own words first, newest first, then files, then assistant text.

Whatever doesn't fit is listed for you, word for word, right after the handover is printed (and in the web app,
under the handover). The handover itself only says how many parts were left out, so the next model knows to ask:
listing their words in it would carry them after all. `--report` adds a coverage line: how many of the sentences
you wrote or attached made it into the handover.

## Files, screenshots and PDFs

A chat web page can't receive files from PCST, so media travels as its extracted text: what a screenshot says,
what was said in a voice note, the text of a PDF. To attach the originals yourself:

```bash
pcst handoff pricing --to claude --media-dir ./pricing-files
copied 3 media files to ./pricing-files (attach them to the new chat if you like)
```

An image whose text contained a secret is never exported or sent as an original.

## When a handoff is refused

If the chat contained a rule like *"this data must not go to hosted AI providers"*, the session carries a
restriction, and a handoff to `claude`, `chatgpt` or `gemini` is refused:

```text
Handoff refused: restriction no_hosted_providers: PHI
This session is restricted to local models. Use --to local.
```

That's deliberate. Remove the restriction in `pcst ui` if it was extracted by mistake.

## Sending through the API

`pcst handoff` is for chat apps. For API use, `pcst render` builds the exact request body for the Anthropic or
OpenAI APIs or an OpenAI-compatible local server, with images and documents as native content blocks where the
target reads them, and `pcst send` calls the model (needs a key). `--fold-back` adds the reply to the session.

```bash
pcst render pricing -t anthropic --format request -o request.json
pcst send pricing -t openai -m "Write the pricing table" --fold-back
```
