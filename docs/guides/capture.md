# Save a chat

`pcst capture` turns a conversation into a saved session. It reads official exports, transcript files and
text you copy from a chat page.

```bash
pcst capture FILE_OR_FOLDER [--list] [--pick N|ID|WORDS] [--all] [--session NAME] [--replace]
pcst capture -          # read from stdin
```

## Getting an export

| app | where | what you get |
|---|---|---|
| ChatGPT | Settings › Data controls › Export data. A download link arrives by email. | a `.zip` with `conversations.json` and the images and files you uploaded |
| Claude.ai | Settings › Privacy › Export data. A download link arrives by email. | a `.zip` with `conversations.json` |
| Gemini | [Google Takeout](https://takeout.google.com) › select **My Activity**, then in its options pick **Gemini Apps** and JSON format | a `.zip` with `My Activity/Gemini Apps/MyActivity.json` |

Pass the `.zip` as it is, the unzipped folder, or the JSON file inside it. PCST detects which app it came from.

!!! note "Export formats change"
    The importers follow the documented shapes of these exports. If an app changes its format and yours doesn't
    load, copying the chat from the page (below) always works.

## Pick a conversation

An export holds every conversation you've had, so list them first:

```bash
$ pcst capture chatgpt-export.zip --list
   1  2026-12-20T10:00:00Z           14 turns  Refactor payment retry logic
   2  2026-12-18T08:12:40Z            6 turns  Holiday plans
   3  2026-12-02T16:03:11Z           31 turns  Pricing page experiment

3 conversations. Capture with --pick <number|title words> or --all.
```

Then capture by number, by id, or by words from the title:

```bash
pcst capture chatgpt-export.zip --pick 1
pcst capture chatgpt-export.zip --pick "pricing" --session pricing
pcst capture chatgpt-export.zip --all
```

The session name defaults to a short form of the conversation title. Give your own with `--session`.

## Copy from the page

Select the whole conversation in your browser and copy it. PCST understands the labels chat apps put on each
turn when you copy ("You said:", "ChatGPT said:", "Gemini", "Copilot", "User:", "Assistant:", and so on).

```bash
pbpaste | pcst capture - --session pricing                 # macOS
wl-paste | pcst capture - --session pricing                # Linux (Wayland)
Get-Clipboard | pcst capture - --session pricing           # Windows PowerShell
```

Text with no speaker labels is saved as one turn from you, which is fine for notes.

In `pcst ui`, the **Capture a chat** button takes pasted text or a dropped export file.

## Transcript files

Also accepted: API message lists in OpenAI or Anthropic format (`[{"role": "user", "content": ...}]`), JSONL with
one message per line, YAML, and plain text with `User:` / `Assistant:` lines. Image, audio and document parts
are kept; see [Images, voice notes and PDFs](../MULTIMODAL.md).

## Keeping a session current

Capture the same conversation again after you've continued it, and PCST adds only the new turns to the
existing session. It remembers which export conversation each session came from, so the same `--pick`
updates instead of duplicating.

```bash
pcst capture chatgpt-export.zip --pick 1        # later, with a fresh export
updated refactor-payment-retry-logic v3: +6 turns
```

The state is **updated**, not rebuilt: a decision you changed is marked superseded, a step that finished moves to
done, and items you edited or confirmed by hand stay as you left them. Use `--replace` to throw the old state
away and extract from scratch.

Every save is a new version. `pcst history NAME` lists them and `pcst diff NAME 1 3` shows what changed.

## Which extractor runs

| | how | when |
|---|---|---|
| **LLM** | sends the scrubbed transcript to Anthropic, OpenAI or your local Ollama and asks for state as JSON | when `pcst init` found a key or Ollama |
| **Rules** | pattern rules over sentences, offline | when there is nothing else, or a model call fails |
| **Host model** | the model in Claude Desktop, Cursor and so on writes the state through MCP | when you save through [MCP](../MCP.md) |

Override per capture with `--extractor rules|llm --provider anthropic|openai|local --model NAME`.
Secrets are scrubbed from the transcript *before* it is sent to a model.

!!! warning "Rules are a fallback"
    The rule extractor does well on chats that state rules and decisions plainly ("we must…", "let's go with…")
    and misses a lot on chats that don't. On scenarios written after the rules were frozen it scored 0.51 where
    correct state scores 1.0. Check the result in `pcst ui`, or use MCP or a model. See [Does it work?](../results.md).
