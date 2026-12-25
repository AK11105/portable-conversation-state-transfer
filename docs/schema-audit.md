# Is the schema enough? An audit (25 Dec 2026)

The short answer: **not on its own, and it wasn't close for coding chats.** PCST's typed state (goals, rules,
decisions, questions, progress, files, preferences) captures the task's *rules*, but most of what people actually
carry in a long chat is *material*: code, error output, documents and the facts inside them. Until this release
the state dropped most of that, and only the verbatim safety net kept it. The schema now has facts, failed
attempts and versioned code, which closes the largest gaps; several others remain and are listed at the end.

## What the evidence says long chats carry

**Published analyses** (we could not read the public datasets themselves: this environment blocks the hosts that
serve WildChat and LMSYS-Chat):

- [WildChat](https://arxiv.org/abs/2405.01470) (1M ChatGPT logs): about 41% of conversations have more than one
  turn, 2.5 turns on average, and only 3.7% go past 10 turns. By first prompt, 61.9% are writing and creative help,
  13.6% analysis, 6.7% coding. Long chats, the ones a handover is for, are the tail.
- [LLMs Get Lost in Multi-Turn Conversation](https://arxiv.org/abs/2505.06120) (Laban et al.): when a task's
  requirements arrive one per turn, models score 39% lower on average than with the same requirements in one
  message. The named failures are answering too early on assumptions, building on their own earlier wrong
  attempts, and losing the middle turns.
- [Human-LLM collaboration in coding, in the wild](https://arxiv.org/abs/2512.10493) (Zhang et al.): in multi-turn
  coding chats, bug fixing dominates from the fifth turn (25.5% of turns at turn 5, 71.4% in 14-turn chats);
  models forgot earlier instructions in 46 of 378 sampled chats, usually 2 to 3 turns later; 18.5% of chats branch
  into a tree rather than a line.

**The owner's own ChatGPT export** (private; split by date before reading, hashes in
`benchmark/sealed/PRIVATE_EXPORT_SPLIT.json`; only these aggregates leave the machine). The 33 chats before
September 2026 were used for this audit; the 24 later ones were run once at the end, unread:

| | earlier 33 chats | later 24 chats (unread) |
|---|---|---|
| turns per chat, median (90th percentile) | 66 (232) | 18 (72) |
| tokens per chat, median (90th percentile) | 45,000 (155,000) | 6,100 (64,000) |
| code blocks per chat, median | 134 | 0 |

Of everything the user typed in the earlier chats, by tokens: **52% pasted code, 33% pasted error output and
logs**, 4% other long pasted text, 10% instructions and statements, 1% questions. By count, 71% of user turns are
short instructions. So a chat is a thin layer of instructions over a thick layer of material.

## Each kind, mapped to the schema

| What a chat carries | Evidence | Before (0.3.0, rules-v4) | Now (0.4.0, rules-v5) |
|---|---|---|---|
| Goal of the task | all | goal | goal |
| Hard rules and limits | all | constraint, when worded as a rule ("must", "never") | also plain wording: "No regular expressions in this one", "It has to stay online" |
| Requirements that arrive a turn at a time | Laban et al. | partly: only rule-like sentences | constraint, from plain statements of what the result should do |
| Decisions, what was ruled out and why | all | decision with rejected alternatives | same |
| Changes of mind ("move it to June instead") | Laban et al., synthetic packs | missed unless worded as a correction rule-v4 knew | decision tagged change, superseding the single item it replaces |
| Whether the user agreed | agreement track | agreement status (0.3.0) | same |
| Open questions, blockers, who they wait on | all | question | same |
| Plan and progress | coding studies | progress | same |
| **Facts in pasted text** (an RSVP count, an owner's name, a limit from a spec) | outcome packs; export | **dropped from the state** | fact, source pasted, from one short quoted block or a run of `Key: value` lines |
| **Things tried that failed** | Laban et al.; Zhang et al.; export (90 pasted errors in the earlier chats) | **dropped** (and a pasted error after a suggestion was even read as accepting it) | attempt, failed, from "I tried X and got Y" and from a pasted error right after the assistant's answer |
| **The code as it is now** | export: median 134 code blocks per chat | file names only, no content, no versions | each code block is a versioned artifact keyed by file or function name; the latest version travels in full, older ones are superseded |
| Files, images, PDFs | multimodal suite | artifact with text read from it | same |
| Preferences and style | all | preference | same |
| Assumed tools and environment | all | capability | same |
| Secrets and restrictions | governance suite | redaction, transfer restriction | same |

Measured on the outcome track's chats, which plant one of each kind ([results](benchmark/outcome.md)): the state
alone carried 67% of the requirements before and **100% (dev, tuned) and 93% (holdout, unseen)** after. On the
earlier half of the export, 65 failed attempts and 1,700 current code versions now appear in the state, where
there were none.

## What the schema still can't represent

Plainly, so nobody leans on it:

- **Branches.** A chat that explores two designs in parallel, or that the user edited and re-ran from an earlier
  message, is flattened into one line. ChatGPT exports keep the tree; PCST reads the current path only.
- **Whole documents and creative work.** A story, an essay or a long spec being written together has no typed
  form beyond "artifact". Its text survives only through the safety net or as a code-like block. Writing is the
  largest category in WildChat, so this matters.
- **Code as a project.** Code versions are keyed by a file or function name guessed from the block. Diffs,
  several files changing together, and "apply this patch to the version above" are not understood; two different
  snippets with the same function name are treated as versions of one.
- **Partial agreement.** "Yes to the first two, not the third" gets one status for the whole suggestion.
- **Relative time.** "Tomorrow", "next Friday" and "in two weeks" are stored as written, not anchored to when they
  were said.
- **Conventions learned from examples.** A style the user showed rather than stated (naming, formatting, tone) is
  not captured.
- **Who owns what, beyond a question's owner.** Several people, roles and responsibilities have no first-class
  place.
- **Confidence the user expressed.** "I think it's 42, check" is stored as a fact like any other.
- **Environment state.** Which commands were run, what's installed, what the file system looks like now: only as
  text in progress items or attempts.

## What this means for trusting PCST

The typed state is a good index of the rules, decisions and material of a task, and now of its current code and
its failures. It is **not** a replacement for the conversation: on the owner's real chats the state alone is about
a quarter of the chat's size, and the default handover, which adds whatever the state doesn't cover, is 58% to 73%
of it. PCST's guarantee with no size limit is that every word the user wrote travels; the typed state is what makes
the important parts findable and labelled. Both claims are measured; neither says how a model *uses* the handover,
which only the [outcome track](benchmark/outcome.md) can, once a model runs.
