# Get started

Five minutes from nothing to a handoff you can paste into another chat.

## 1. Install

=== "pipx (recommended)"

    ```bash
    pipx install git+https://github.com/AK11105/portable-conversation-state-transfer
    ```

    [pipx](https://pipx.pypa.io) puts the `pcst` command on your PATH in its own environment.
    To read text from PDFs, add pypdf to that environment: `pipx inject pcst pypdf`.

=== "pip"

    ```bash
    python -m venv .venv && . .venv/bin/activate
    pip install "pcst[media] @ git+https://github.com/AK11105/portable-conversation-state-transfer"
    ```

=== "From a clone"

    ```bash
    git clone https://github.com/AK11105/portable-conversation-state-transfer
    cd portable-conversation-state-transfer
    python -m venv .venv && . .venv/bin/activate
    pip install -e ".[dev]"
    pytest -q
    ```

You need Python 3.10 or newer. PCST's only required dependencies are `pydantic` and `pyyaml`; model calls use
the standard library.

## 2. Set up

```bash
pcst init
```

```text
PCST home: /Users/you/.pcst
Found:
  ANTHROPIC_API_KEY  no
  OPENAI_API_KEY     no
  Ollama (local)     not running
  PDF text (pypdf)   yes

Using offline rule extraction; falls back to rules if a call fails.
Default handoff target: claude, budget no limit, safety net on
```

`init` looks for an Anthropic or OpenAI key and for a local [Ollama](https://ollama.com) server, and picks the
best way to extract state from what it finds. With none of them, PCST still works, using rules. Run `pcst init`
again after you add a key. Details: [Configuration](configuration.md).

!!! tip "No API key? Use MCP"
    If you use Claude Desktop, Claude Code, Cursor, VS Code or Windsurf, connect PCST to it and the model you're
    already talking to writes the state. That's the most accurate path and needs no key. [MCP setup](MCP.md).

## 3. Try the demo

```bash
pcst demo
```

This loads two sample chats, one in ChatGPT's export format and one in Claude's, prints the state PCST found and a
ChatGPT handoff. Nothing leaves your machine.

## 4. Save one of your own chats

=== "From an export"

    Download your data (see [Save a chat](guides/capture.md#getting-an-export) for where), then:

    ```bash
    pcst capture ~/Downloads/chatgpt-export.zip --list        # numbered list of conversations
    pcst capture ~/Downloads/chatgpt-export.zip --pick 3      # or --pick "billing"
    ```

=== "Copy from the page"

    Select the whole conversation in the browser, copy it, then:

    ```bash
    pbpaste | pcst capture - --session pricing        # macOS
    xclip -o | pcst capture - --session pricing       # Linux
    ```

    Or paste it into the box in `pcst ui`.

=== "From Claude, live"

    After [connecting PCST](MCP.md), say in the chat:

    > Save this task to pcst as pricing.

## 5. Continue somewhere else

```bash
pcst handoff pricing --to chatgpt --copy
```

Open a new chat in ChatGPT and paste. The handoff asks the new model to reply with where the task stands and what
it would do next, so you can check it understood before it starts working.

Other targets: `claude`, `gemini`, `local` (a compact form for small local models) and `generic`.

## 6. Look at what was saved

```bash
pcst state pricing      # in the terminal
pcst ui                 # in your browser, where you can also fix things
```

If extraction got something wrong, fix it. Your edits are marked as confirmed and outrank extraction from then on.
[Review and fix the state](guides/editing.md).

## Where things live

| | |
|---|---|
| Sessions, versions, transcripts | `~/.pcst/pcst.sqlite` |
| Images and files from chats | `~/.pcst/media/` (stored once by content hash) |
| Settings | `~/.pcst/config.json` |

Set `PCST_HOME` to keep them somewhere else, for example one folder per project.
