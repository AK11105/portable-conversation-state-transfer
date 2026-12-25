# Using PCST from Claude Desktop, Claude Code, Cursor and others (MCP)

`pcst mcp` runs a Model Context Protocol server on stdio. The app you chat in starts it for you; you never run
it by hand. Once it's connected, the model you're talking to can save the task's state, load it in another app
and keep it current, with no API key needed for PCST.

!!! warning "What the model saves is its own account"
    When a model saves state through MCP, it is describing its own conversation from its own context, with all
    the weaknesses described in [Why not just ask the model?](why.md). PCST marks every such item as a
    self-report. To check it, download the app's chat export and capture it into the same session:

    ```bash
    pcst capture claude-export.zip --pick "billing" --session billing-retries
    ```

    Each saved item is then labelled *found*, *not found* or *contradicted* by the record, and what the model
    left out is added from the record. MCP is the convenient path; the export is the record.

## Connect

`pcst connect <app>` prints the exact config for your install, with absolute paths (desktop apps don't see
your shell's PATH). Add `--write` to merge it into the app's config file; the old file is kept as `.bak`.

```bash
pcst connect claude-desktop --write
pcst connect claude-code            # prints a `claude mcp add` command to run once
pcst connect cursor --write         # ~/.cursor/mcp.json
pcst connect vscode --write         # .vscode/mcp.json in the current folder
pcst connect windsurf --write       # ~/.codeium/windsurf/mcp_config.json
```

If you'd rather edit the files yourself:

**Claude Desktop** (`~/Library/Application Support/Claude/claude_desktop_config.json` on macOS,
`%APPDATA%\Claude\claude_desktop_config.json` on Windows), then quit and reopen the app:

```json
{ "mcpServers": { "pcst": { "command": "/full/path/to/pcst", "args": ["mcp"] } } }
```

`which pcst` (or `where pcst` on Windows) gives the full path. With pipx it's usually `~/.local/bin/pcst`.

**Claude Code**:

```bash
claude mcp add --scope user pcst -- /full/path/to/pcst mcp
```

**Cursor** (`~/.cursor/mcp.json`, or `.cursor/mcp.json` in a project), **Windsurf**: the same `mcpServers` block
as Claude Desktop.

**VS Code** (`.vscode/mcp.json`):

```json
{ "servers": { "pcst": { "type": "stdio", "command": "/full/path/to/pcst", "args": ["mcp"] } } }
```

Any other MCP client: command `pcst`, arguments `mcp`, transport stdio. To use a different store, put
`--db /path/store.sqlite` before `mcp`, or set `PCST_HOME` in the server's `env`.

## Use

Just ask in plain words:

- *"Save this task to pcst as billing-retries."* The model calls `pcst_save_state` with the goals, hard rules,
  decisions, open questions and progress of the conversation.
- *"Update billing-retries in pcst."* Same call; new items are merged, duplicates kept once, and a changed
  decision is marked superseded rather than left standing next to its replacement.
- In another app: *"Resume billing-retries from pcst."* The model calls `pcst_handoff` and continues from the
  state and, word for word, everything the state doesn't cover, with secrets scrubbed. There's no size limit
  unless the model passes a budget; then what didn't fit is listed at the end.
- *"What tasks do I have in pcst?"*, *"Mark the RetryLedger done"*, *"Add a hard rule: never touch prod."*

Many apps also show PCST's two prompts, **save_this_task** and **resume_task**, in their prompt or slash menu,
and each session as a resource (`pcst://session/<name>`) you can attach.

The same sessions are visible in `pcst ui`, `pcst list` and `pcst handoff`, so you can save from Claude Desktop
and paste into ChatGPT on the web.

## Tools

| tool | what it does |
|---|---|
| `pcst_save_state` | save or merge state the model writes (`mode`: merge or replace) |
| `pcst_capture_transcript` | extract state from a pasted transcript with PCST's own extractor |
| `pcst_list_sessions` | saved sessions with counts and blockers |
| `pcst_get_state` | one session as markdown, with ids for editing |
| `pcst_handoff` | the governed handoff for a target (`claude`, `chatgpt`, `gemini`, `local`, `generic`) |
| `pcst_add_item`, `pcst_update_item` | add or change one item (mark done, resolve a question, supersede a decision) |
| `pcst_search` | find items and turns across sessions |
| `pcst_unsettled` | list the few items the user never settled, to ask them about. Read-only: the user records answers with `pcst review` or in the web app, so a model can't mark something as agreed |

## Notes

- In `pcst ui`, self-reported items carry a badge: *model's report* until checked, then *checked*, *not in chat
  record* or *contradicted by chat*. Handoffs label the last two so the next model doesn't treat them as settled.

- Everything stays on your machine in `~/.pcst`. The server makes no network calls of its own.
- Secrets in what the model saves are scrubbed before storage, and sessions marked local-only refuse handoffs to
  hosted targets.
- Tested with a scripted MCP client over stdio (protocol versions 2025-06-18, 2025-03-26 and 2024-11-05). The
  config snippets follow each app's documented format; they weren't run inside each app here.
