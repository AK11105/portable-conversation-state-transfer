# Multimodal chats: images, audio, PDFs, video

Real working sessions are not only text. The decision is on a whiteboard photo, the deadline change is in a
voice note, the hard limit is on page 3 of a PDF, and someone pasted a screenshot of their `.env`. PCST treats
media the same way it treats text: as a source of typed, governed state, with provenance that says where each
fact came from and how it was read.

## How it works

```
message part (OpenAI image_url / input_audio / file, Anthropic image / document, or a local path)
   │  events.py      MediaPart on the event; a placeholder like [image: board.png (e0.m0)] stays in the text
   ▼
media.MediaStore     bytes stored once by sha256 (content-addressed); the state only keeps the hash
   │
media.derive_all     a text form, derived ONCE and cached by (sha256, method):
   │                   image    VisionDeriver     OCR of all visible text + a short description
   │                   audio    SpeechDeriver     speech-to-text (OpenAI-compatible /audio/transcriptions)
   │                   video    VideoDeriver      ffmpeg keyframes -> vision, audio track -> speech
   │                   PDF      PdfDeriver        text layer via pypdf (scanned PDFs get confidence 0.1)
   │                   text     TextDeriver       plain decode
   ▼
extractor            every medium becomes an Artifact (modality, mime, sha256, derived text, method, confidence);
   │                 facts in the derived text become ordinary items. A rule found only in a screenshot is
   │                 still a hard constraint (protected), with provenance.via_artifact and provenance.method,
   │                 and confidence scaled by the derivation's confidence
   ▼
governance           derived text is scrubbed like any text. If a medium's derived text contained a secret,
   │                 the artifact is flagged and its original is never sent natively
   ▼
planner + adapters   per target capability envelope (RFC 14.3):
                       target reads the modality -> original attached natively (Anthropic image/document
                                                    blocks, OpenAI image_url / file / input_audio parts)
                       target can't read it      -> derived text inline, with method and confidence
                       nothing usable            -> reference only
                     every choice is written to the transfer report's degradation["media"]
```

An artifact that a protected fact was read from is itself carried as protected, so the source stays
referenceable wherever the fact goes.

Default envelopes (override with `--caps image,document` or `TransferRequest(capabilities=...)`):

| target | reads natively |
|---|---|
| anthropic | image, document |
| openai | image, document |
| gemini | image, document, audio, video |
| local / ollama / vllm | nothing (set `--caps image` for a local vision model) |

## Using it

```bash
# media in OpenAI or Anthropic exports are picked up automatically; PDFs and text files need nothing else
pcst ingest chat_with_screenshots.json -s s1 --media-provider anthropic   # captions/OCR images with a vision model
pcst render s1 -t local                    # text-only target: derived text inline
pcst render s1 -t anthropic --format request   # originals attached as image/document blocks
pcst render s1 -t local --caps image       # a local vision model (e.g. LLaVA via Ollama)
```

Speech needs `OPENAI_API_KEY` or `PCST_ASR_BASE_URL` (any whisper-compatible server). Video needs ffmpeg plus
the vision and speech derivers. Without a provider, images and audio are kept as references and the transfer
report says that their content was not available.

## Results (offline; `pcst bench-multimodal`, full output in results/MULTIMODAL.md)

Four scenarios where the key fact lives only in a medium: a whiteboard photo (rule + decision + open
question), a manager's voice note (date change that supersedes the text, plus a hard stop), a PDF spec (three
hard requirements, extracted for real) with an error screenshot, and a Slack screenshot that reverses a
datastore decision next to a terminal screenshot showing a password. Long sessions (noise=12), no budget limit:

| condition | text-only target | media-capable target | secrets leaked | tokens (media-capable) |
|---|---|---|---|---|
| transcript, media as placeholders (+ originals if the target reads them) | 0.43 | 0.68 | yes | 2,940 |
| transcript with derived text inlined | 0.86 | 0.86 | yes | 1,584 |
| extractive summary with derived text | 0.86 | 0.86 | yes | 1,738 |
| PCST, rule extractor | 0.82 | 0.82 | no | 1,732 |
| PCST, rule extractor + verbatim fill | **1.00** | **1.00** | no | 3,312 |
| PCST, perfect extraction | **1.00** | **1.00** | no | 1,375 |

What this says:

1. **Without derivation, media are lost.** A text-only model given the transcript sees `[image: ...]` and
   nothing else: 0.43, and it keeps only 5 of 11 protected items. Even image-capable targets only reach 0.68,
   because audio isn't readable and placeholders cut by the budget take their originals with them.
2. **Derive once, then govern.** Inlining derived text fixes most of the content (0.86), but every caption-based
   baseline leaks the password that was visible in a screenshot. PCST scrubs it and refuses to send that image's
   original, which no baseline can do.
3. **Media are expensive to resend.** Attaching originals costs about 1,100 tokens per image on every transfer.
   PCST derives each medium exactly once (the benchmark checks this) and sends the original only where the target
   can read it.
4. **Extraction is still the gap.** The rule extractor gets 0.82 here: it misses a decision stated in plain text
   ("Use Python with FastAPI") and splits a blocker from its owner. `+fill` closes it.

## Limits

- **Image and audio derivations are fixtures** written into the scenarios: what a vision or speech model
  would read. No vision or speech model was called. The media files themselves are small stand-ins
  (`scripts/make_media.py`). Real derivation quality is unmeasured. Run with `--media-provider` to measure it.
- **The PDF is real.** Its text layer is extracted by pypdf during the benchmark.
- **Native delivery is scored with a proxy.** When an original is attached, the target is credited with what
  the derivation read from it, which assumes the target reads that medium at least as well.
- **Token costs for originals are flat estimates** (image 1,100, PDF 1,500, audio 1,200, video 3,000). Providers
  bill by resolution, pages and duration.
- **The scenario set is small.** Four multimodal scenarios, written by this build after the media support was
  coded and not used to tune the extractor.
- **Video isn't tested end to end.** The deriver (ffmpeg keyframes plus audio track) exists but has no
  scenario, because it needs a real vision model to say anything.
