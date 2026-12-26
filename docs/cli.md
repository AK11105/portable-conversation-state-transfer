# Commands

Every command takes `--db PATH` before the command name to use a different store
(`pcst --db ./project.sqlite list`). `pcst COMMAND --help` shows all options.

## Everyday

| command | what it does |
|---|---|
| `pcst init` | Detect API keys, Ollama and PDF support; choose the extractor; write `~/.pcst/config.json`. Options: `--provider anthropic\|openai\|local`, `--model`, `--rules` (always offline), `--target` (default handoff target). |
| `pcst demo` | Load two sample sessions (a ChatGPT export and a Claude export) and print a handoff. |
| `pcst capture FILE\|DIR\|-` | Save a chat from an export, a transcript file or stdin. `--list`, `--pick N\|ID\|WORDS`, `--all`, `--session NAME`, `--replace`, `--quiet`, `--extractor auto\|rules\|llm`, `--provider`, `--model`, `--media-provider anthropic\|openai`. Capturing into an existing session adds the new turns and checks anything a model saved there against the record. |
| `pcst handoff SESSION` | Paste-ready text to continue in another chat. `--to claude\|chatgpt\|gemini\|local\|generic`, `-b TOKENS` (optional; no limit by default), `--fill on\|off` (safety net, on by default), `--report`, `--intent`, `--copy`, `--out FILE`, `--media-dir DIR`, `--review` (check unsettled items first). |
| `pcst review SESSION` | The few items that were never settled (argued about, or suggested and never answered). Answer y, n or Enter (skip) for each; skipped ones travel as unconfirmed. `-a ID=yes\|no\|skip` answers without prompting; `--limit N`; `--json`. `pcst handoff --review` runs it first. |
| `pcst list` | Sessions with item counts and blockers. `--json` for scripts. |
| `pcst state SESSION` | The state as markdown, with ids and flags. `--all` includes superseded items; `--version N` shows an older one. |
| `pcst search WORDS` | Find items and conversation turns across all sessions. |
| `pcst check SESSION` | Check items a model saved over MCP against the session's chat record. |
| `pcst ui` | Open the local web UI. `--port` (default 8765), `--host`, `--no-browser`. |

## Editing

```bash
pcst edit SESSION add KIND TEXT [--strength hard|soft] [--status S] [--blocking] [--supersedes ID]
pcst edit SESSION set ID [--text T] [--status S] [--strength hard|soft] [--blocking true|false] [--confirm]
pcst edit SESSION confirm ID
pcst edit SESSION rm ID
```

`KIND` is one of `goal`, `constraint`, `decision`, `question`, `progress`, `artifact`, `capability`, `preference`.
Statuses: goals `active|completed|blocked|abandoned`; constraints `active|superseded|expired`; decisions
`accepted|superseded|deprecated`; questions `open|resolved|abandoned`; progress `done|active|pending|blocked`.

## MCP

| command | what it does |
|---|---|
| `pcst mcp` | Run the MCP server on stdio. Apps start this themselves; you don't run it by hand. |
| `pcst connect APP` | Print the MCP config for `claude-desktop`, `claude-code`, `cursor`, `vscode` or `windsurf`, with absolute paths. `--write` merges it into the app's config file and keeps a `.bak`. |

## History, portability, cleanup

| command | what it does |
|---|---|
| `pcst history SESSION` | Every version with its note. |
| `pcst diff SESSION V1 V2` | What was added, removed and changed between two versions. |
| `pcst export SESSION -o FILE` | One portable JSON file with the state (`--version N` for an older one). |
| `pcst import FILE [--session NAME]` | Load an exported file, optionally under a new name (lineage is kept). |
| `pcst delete SESSION` | Remove a session with all its versions, turns and transfer records. |
| `pcst sessions` | Low-level session list. |
| `pcst schema -o FILE` | The JSON Schema of the state format. |

## API and low-level

| command | what it does |
|---|---|
| `pcst render SESSION -t anthropic\|openai\|local\|json` | The payload for an API target. `--format request` gives the exact request body. `-i INTENT`, `-b` (optional limit), `--no-safety-net` (state only), `--tail N`, `--fill` (legacy recent turns), `--strict` (fail rather than overflow), `--caps image,document`, `-m MESSAGE`, `-o FILE`. |
| `pcst send SESSION -t TARGET -m MESSAGE` | Render and call the model (needs its key). `--fold-back` adds the reply to the session. |
| `pcst ingest FILE -s NAME` / `pcst update FILE -s NAME` | Older, lower-level forms of capture for transcript files. |
| `pcst show SESSION` | Older form of `state`. |

## Benchmarks

| command | what it does |
|---|---|
| `pcst bench` | Offline payload and extraction benchmark on the text scenarios; writes `results/REPORT.md`. `--split`, `--extractor llm --provider P` to add the LLM extractor. |
| `pcst bench-multimodal` | Facts that live only in images, audio and PDFs. |
| `pcst bench-behavior --provider P` | Sends each handoff to a real model with a tempting next message and grades the reply. Needs a key. |
| `crosshand outcome --out DIR [--model-a M --model-b M]` | Outcome track: model A continues the chat vs model B on a handover, scored by hidden tests and rules, with token and dollar costs. Without models, only the model-free part runs. Models can be `sidecar:claude-code/sonnet`, `sidecar:codex/default` and the like; `benchmark/run-outcome.ps1` (Windows) and `benchmark/run-outcome.sh` run everything in one go. |
| `crosshand agree --out DIR` | Crosshand's agreement track: does a handover say what the user agreed to, acted on, argued about or turned down? Model-free. `--pack` for the holdout. |

Errors print one line (`pcst: no state for session 'x'. Run pcst list to see your sessions.`) and exit with
status 2. Set `PCST_DEBUG=1` for the full traceback.
