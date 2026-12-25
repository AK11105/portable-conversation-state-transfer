# The web UI

```bash
pcst ui                  # opens http://localhost:8765 in your browser
pcst ui --port 9000 --no-browser
```

A single local page over the same sessions the CLI and MCP server use. Close it with ++ctrl+c++ in the terminal.

## What's on it

**Left: your sessions.** Each with its title, version, a count of items by kind, and how many blockers it has.

**Middle: the state.** One card per item, grouped into goals, hard constraints, settled decisions, open questions
and blockers, progress, dependencies, files and media, capability assumptions and preferences. Badges show what
matters at a glance:

| badge | means |
|---|---|
| **protected** | never dropped from a handoff (hard rules, blockers, blocked steps) |
| *blocked* / *blocking* | work waits on this |
| *soft* | a preference, not a hard rule |
| *confirmed* | you wrote or confirmed it; it outranks extraction |
| *from a3* | read from a file or screenshot (here artifact `a3`) |

Hover over a card for its actions:

- **✎ edit** the text (or double-click it). ++enter++ saves, ++esc++ cancels.
- **status** dropdown, for example to mark a step done or a question resolved.
- **✓ confirm** an item that extraction got right.
- **ⓘ where it came from**: which turns, which extractor, its confidence, the sentence it was taken from, and the
  file it was read from, if any.
- **✕ remove** an item that's wrong.

**+ add** at each section heading adds an item by hand. *Show superseded* reveals decisions and rules that were
later changed, with what replaced them. Restrictions, unresolved conflicts and the number of secrets redacted
appear at the top.

**Right: continue in another chat.** If some items were never settled, a box at the top lists the few that
matter most (things the assistant suggested that you never answered, and things you argued about without
deciding), each with **Confirm**, **Reject** and **Skip**. Skipped items are marked unconfirmed in the handoff,
and the next model is told to check them with you. Pick a target, an optional token limit (empty means none, so every fact is
carried) and whether to keep the safety net on. The line under the button says whether everything you said is
included, or how many parts were left out to fit. The handoff
preview updates as you change them; **Copy handoff** puts it on your clipboard. Below it, the session's version
history and past handoffs.

**Capture a chat** (top right) takes a dropped export file (`.zip` or `conversations.json` from ChatGPT, Claude.ai
or Google Takeout; you pick the conversation from a list) or pasted text.

**Search** (top) finds words across every session's items and conversation turns.

## Privacy and safety

The server listens on `127.0.0.1` only. Each launch creates a random token that the page sends with every request,
and requests with another `Host` header are refused, so other websites open in your browser can't read or change
your sessions. Pages are served with a strict content security policy. Nothing is sent anywhere unless you
capture with an LLM extractor, which sends the scrubbed transcript to the provider you configured.
