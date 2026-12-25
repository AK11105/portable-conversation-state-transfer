# FAQ and limits

## Questions

??? question "Isn't this just a summary?"
    No. A summary is prose written by a model from its memory of the chat. PCST's state is extracted from the
    chat export, split into typed items (a hard rule is not a preference, a settled decision is not an open
    question), each linked to the messages it came from, versioned, and governed. Hard rules can't be dropped to
    save space, changed decisions don't come back in their old form, and secrets are removed. See
    [Why not just ask the model?](why.md).

??? question "Why not use ChatGPT's or Claude's built-in memory?"
    Built-in memory belongs to one provider, holds general facts about you rather than the state of a specific
    task, and you can't move it, diff it or check it. PCST is task-scoped, provider-neutral and yours: a file on
    your machine you can read, edit, export and hand to any model.

??? question "Do I need an API key?"
    No. Without one PCST uses its rule extractor, and you can always save through MCP or fix the state by hand.
    A key (or Ollama) makes extraction from exports much better.

??? question "Does anything leave my machine?"
    Only when you choose a model to do work: the LLM extractor sends the transcript, with secrets scrubbed first,
    to the provider you configured, and reading images or audio sends them to the media provider. Handoffs are
    text you paste yourself. The web UI and the MCP server make no network calls of their own.

??? question "What if extraction gets something wrong?"
    Fix it in `pcst ui` or with `pcst edit`. Your edits are marked as confirmed and win over later extraction.
    Each item's ⓘ shows the sentence it came from, so you can see why it was extracted.

??? question "What happens when I keep working after a handoff?"
    Capture the new chat into the same session (`pcst capture export.zip --pick 3 --session pricing`). New turns
    are added and the state is updated, not rebuilt: superseded decisions are linked to their replacements and
    your edits stay.

??? question "Can a teammate pick up my task?"
    Yes. `pcst export pricing -o pricing.pcs.json` gives one JSON file with the full state and its provenance;
    they run `pcst import pricing.pcs.json`. Or just send them the handoff text.

??? question "Which models work as the target?"
    Any chat model you can paste text into. The `claude`, `chatgpt` and `gemini` targets are formatted for those
    apps; `local` is compact for small models; `generic` is plain markdown. For API use, `pcst render` builds
    request bodies for the Anthropic and OpenAI APIs and OpenAI-compatible servers (Ollama, vLLM, llama.cpp).

??? question "Will the next model actually follow the state?"
    The handoff tells it to treat the state as authoritative and to reply first with where the task stands, so
    you can check before it starts. Whether models reliably act on it is what the behavioral benchmark measures,
    and that hasn't been run against real models yet. See [Does it work?](results.md).

## Limits

- **Rule extraction is a fallback.** It catches rules and decisions stated plainly and misses others. Use an LLM
  extractor, MCP, or check the result in `pcst ui`.
- **Not yet benchmarked against real models:** the LLM extractor, image and speech reading, and the behavioral
  benchmark. They're built and tested with mocks; the numbers on [Does it work?](results.md) are offline and
  payload-level.
- **Export formats.** The importers follow the documented shapes of the ChatGPT, Claude.ai and Google Takeout
  exports, which change without notice. Copying the chat from the page always works as a fallback.
- **Gemini Takeout has no conversation boundaries**, so turns are grouped into conversations by a 30-minute gap.
- **Claude.ai exports** include attachment text but not image files, so images from Claude chats are kept as
  references only.
- **Very long chats** (over about 60,000 tokens) are too long for one LLM extraction call; PCST falls back to rules
  for them for now.
- **Self-report checks are lexical.** Checking what a model saved against the record matches words and negation,
  so a paraphrase can show as *not found*. It never deletes anything; it labels items for you to look at.
- **Clipboard.** `--copy` needs pbcopy (macOS), wl-copy, xclip or xsel (Linux), or clip (Windows); otherwise use
  `--out`.
- **One user.** The store is a local SQLite file. There's no sync or sharing beyond export and import.
