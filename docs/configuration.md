# Configuration

`pcst init` writes `~/.pcst/config.json`. You can edit it by hand or run
`pcst init` again; options passed on the command line always win.

```json
{
  "extractor": "llm",
  "provider": "anthropic",
  "model": null,
  "media_provider": "anthropic",
  "default_target": "claude",
  "default_budget": null,
  "fill": true,
  "local_base_url": null
}
```

| key | meaning |
|---|---|
| `extractor` | `auto` (LLM when a provider is set, else rules), `llm` or `rules` |
| `provider` | `anthropic`, `openai` or `local` (any OpenAI-compatible server) for the LLM extractor |
| `model` | model name for the extractor; empty means the provider's default in PCST |
| `media_provider` | who reads images and video frames: `anthropic` or `openai`; PDFs and text files need none |
| `default_target` | `pcst handoff` target when `--to` is omitted |
| `default_budget` | optional token limit for handoffs. `null` (the default) or `0` means no limit, so every fact is carried |
| `fill` | the safety net: carry, word for word, everything the extracted state doesn't cover (default `true`) |
| `local_base_url` | base URL of a local server, for example `http://localhost:11434/v1` for Ollama |

## What `init` picks

1. `ANTHROPIC_API_KEY` set: LLM extraction and media reading with Anthropic.
2. Else `OPENAI_API_KEY`: the same with OpenAI.
3. Else Ollama running: LLM extraction with a local model, preferring `qwen2.5:7b-instruct`, then
   `qwen2.5:7b`, `llama3.1:8b`, `mistral`, `qwen2.5:3b`, else the first model you have. Try
   `ollama pull qwen2.5:7b-instruct` first.
4. Else rules, offline.

Whatever is chosen, a failed model call falls back to rules for that capture and says so.

## Environment variables

| variable | for |
|---|---|
| `PCST_HOME` | where sessions, media and config live (default `~/.pcst`) |
| `ANTHROPIC_API_KEY`, `PCST_ANTHROPIC_BASE_URL` | Anthropic: extraction, image and PDF reading, `send`, benchmarks |
| `OPENAI_API_KEY`, `OPENAI_BASE_URL` | OpenAI: the same |
| `PCST_LOCAL_BASE_URL`, `PCST_LOCAL_API_KEY` | an OpenAI-compatible local server (default `http://localhost:11434/v1`) |
| `PCST_OLLAMA_URL` | where `init` looks for Ollama (default `http://localhost:11434`) |
| `PCST_ASR_BASE_URL`, `PCST_ASR_API_KEY` | a Whisper-compatible speech-to-text endpoint for voice notes |
| `PCST_DEBUG=1` | full tracebacks instead of one-line errors |

Keys are read from the environment only; PCST never writes them to its config or store.

## Several stores

Keep separate stores per client or project with `PCST_HOME=~/work/acme/.pcst` or `pcst --db path list`. The
MCP config written by `pcst connect` includes `PCST_HOME` when it is set, so an app can use a specific store.
