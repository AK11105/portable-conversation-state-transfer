# Where Crosshand is weak: a critique

Written to find where the benchmark is too easy, measures the wrong thing, or flatters PCST, so the numbers
elsewhere can be read for what they are. Each point says what was done about it, if anything.

## It flatters PCST

1. **"The default carries 100% of key facts" is close to tautological.** The default handover carries, word for
   word, every user sentence the state doesn't cover. A check that looks for the fact's words in the handover can
   hardly fail against that, and the whole transcript scores 100% too. The number proves the safety net works; it
   doesn't prove the handover is good. *Done:* the state-only score is reported beside it everywhere, and the
   [outcome track](outcome.md) scores what a model does with the handover instead of what words it contains.
2. **The size claim was measured on the wrong chats.** On Crosshand's packs the default was about half the size of
   the transcript. On the owner's real chats it is **58% to 73%** of the chat, median 32,000 tokens for a
   45,000-token chat, because real chats are mostly pasted code and logs, which the safety net carries. *Done:*
   the real-chat figure is now on the [schema audit](../schema-audit.md) and this page.
3. **Budgeted numbers overshoot the budget.** At a 512-token limit, PCST's handovers in the older benchmark are often
   550 to 650 tokens, and that benchmark doesn't cut them. Fitting exactly cost 10 to 20 points there. *Not fixed;*
   Crosshand's own runs do cut to the budget, so its numbers are fair.
4. **One author wrote the packs and PCST.** Every holdout was written in a separate pass and sealed before PCST
   changed, but the phrasings come from the same head, and the extractor's cue words were tuned on dev packs written
   in the same style. Holdout scores are less inflated than dev scores, not uninflated. *Partly addressed:* the
   owner's own chats are now a real-world check, split by date and sealed before reading.
5. **The checks match words literally.** A handover that paraphrases a fact correctly fails; one that copies it
   word for word passes. That favours verbatim methods, PCST's safety net among them, over summaries.

## It's too easy

6. **Every requirement is stated once, clearly, near a cue.** Real chats have requirements implied by examples,
   changed half-way through a sentence, or agreed to after three turns of drift. The agreement and outcome packs
   put a yes or a no right after what it answers.
7. **The chats are templated and short on code.** 85% of what the owner typed in real chats was pasted code and
   error output; Crosshand's main packs have almost none. *Done:* half of the outcome tasks are code tasks with
   hidden tests, a failed fix and a pasted error, but they are small single-function tasks, not projects.
8. **Off-topic filler is easy to spot.** It is everyday small talk with no overlap with the task. Real noise is
   on-topic: dead-end designs, superseded code, half-finished ideas.
9. **The sizes are small.** 8 outcome tasks per pack, 12 to 16 agreement chats, 45 and 30 main chats. A 20-point
   difference on the outcome track is within noise. Reports must give intervals.

## It measures the wrong thing, or not yet

10. **No model has run.** Every behaviour number on the main track comes from a mock target that answers correctly
    exactly when the fact is in its input, so it restates availability. The outcome track reports no mock numbers
    at all. Until a model runs, Crosshand measures what is handed over, not what happens next.
11. **Model A is not ground truth.** Treating the original model's answer as correct would reward copying its
    mistakes, and the published work shows models lose track in exactly these chats. *Done:* the outcome track's
    checker defines success; agreement with A is reported second.
12. **Cost was never measured.** *Done:* the outcome track computes it. It does not favour PCST across the board:
    with the original chat still in the provider's prompt cache, model A continuing is about as cheap as handing
    over for a single follow-up, and PCST's LLM extractor costs more than it saves unless the conversation goes on
    for many more turns. The rule extractor is free, and a cold cache or a long continuation favours the handover.

## Found by the first real run (26 Dec 2026)

13. **A requirement could count as "reached" when only the wrong option was there.** A requirement's anchor
    words are alternatives, and one requirement listed both the turned-down plan and its replacement. A handover that
    kept the turned-down plan and lost the replacement still counted as carrying it. On the tuned-on pack 7 of 27
    requirements use alternatives, most of them synonyms; on the unseen pack 2 of 27, not inspected. The coverage
    numbers are an upper bound until those are split.
14. **"Every sentence travels" includes the noise.** With no limit the default handover adds back the user's
    off-topic asides word for word. Small models were distracted by them; whether strong ones are is untested.

15. **Sampling noise can pass for a finding.** The first run sampled each answer once at the server's default
    temperature; on 8 scenarios that alone moved results by one or two tasks. Runs on servers that take it now use
    temperature 0, and the cache key records it. Claude Code and Codex can't take it, so plan runs stay single samples.

## A bug found while writing this

The outcome generator put off-topic filler before every user turn, including short replies like "Yes, do that",
which then came after an unrelated exchange instead of the suggestion they answered. No reader could tell what such
a reply agreed to. It was fixed before any model ran, logged in the
[protocol's change log](PROTOCOL-outcome.md#changes-after-freezing), and both packs' "before" numbers were
recomputed; the results under the old generator are kept.
