# Did the user agree? The agreement track

A handover has to say more than *what* was discussed. It has to say *how settled* each thing is. In a real chat
the assistant suggests things and states things, and the user answers some of them and not others. Silence is
not a yes, a long argument is not an agreement, and something the user turned down shouldn't come back as a fresh
idea in the next model. None of the benchmarks we compared Crosshand with tests this
([similar benchmarks](related.md)), so Crosshand now has a track for it.

Every number on this page is **real**: each handover is checked against the answer key, and no model is
involved. Whether a model then *acts* on the tags (checks first, doesn't re-propose) needs a model run, which
hasn't happened yet.

## The short version (25 Dec 2026)

| On chats PCST was never tuned on (agreement holdout, 96 items in 12 chats) | Before | After |
|---|---|---|
| Items carried into the handover | 73% | **100%** |
| Items labelled with the right status | 0% | **95%** (97% after the 26 Dec fix) |
| Things the user never agreed to, presented as agreed | 0% | **0%** |
| Rejections lost or not marked as rejected | 100% | **8%** |
| Things nobody answered (suggestions and facts) carried | 17% | **100%** |

"Before" is PCST as it was in the morning: it carried most items but said nothing about whether the user agreed.
"After" is PCST's default today. On the chats it was tuned on (dev, 128 items) it gets 100% on every line; that
number is tuned, so the holdout is the one to go by.

## What the track asks

Each chat is a task (an event pipeline, a garden, a conference, a newsletter; a bakery, a thesis, a home lab in
the holdout) with eight planted items, one of each kind, spread through filler and off-topic asides:

| What happens in the chat | Correct status | Tag in the handover |
|---|---|---|
| The assistant suggests it and the user says yes | confirmed | `[confirmed]` |
| They argue, then the user agrees | confirmed | `[confirmed]` |
| The user never says yes but acts on it ("I created the partitions...") | accepted by use | `[accepted by use]` |
| The user moves on to something else | unacknowledged | `[unconfirmed]` |
| The assistant states a fact or a limit and nobody responds | unacknowledged | `[unconfirmed]` |
| They argue and the chat moves on unsettled | contested | `[contested]` |
| The user says no | rejected | `[rejected]` |
| They argue, then the user says no | rejected | `[rejected]` |

The rules were frozen before PCST could do any of this: the [protocol](PROTOCOL-agreement.md), the answer keys,
the scoring code and both packs were committed first, and the holdout pack's hash was committed with them
([`AGREE_HOLDOUT_SEAL.json`](https://github.com/AK11105/portable-conversation-state-transfer/blob/main/benchmark/sealed/AGREE_HOLDOUT_SEAL.json)).
PCST was tuned on the dev pack only, and the holdout was run once, on committed code. Of the holdout, only the
totals below were read, never the chats behind a miss.

## Results by method

| Holdout (unseen) | Carried | Right status | False agreement | Lost rejection | Tokens |
|---|---|---|---|---|---|
| Whole transcript | 100% | 0% | 0% | 100% | 6,707 |
| Recent turns, 4,096 tokens | 62% | 0% | 0% | 100% | 2,776 |
| Recent turns, 1,024 tokens | 34% | 0% | 0% | 100% | 979 |
| Keyword baseline | 0% | 0% | 0% | 100% | 15 |
| PCST state only | 100% | 95% | 0% | 8% | 1,128 |
| **PCST default** | **100%** | **95%** | **0%** | **8%** | **1,647** |

| Dev (tuned on) | Carried | Right status | False agreement | Lost rejection | Tokens |
|---|---|---|---|---|---|
| Whole transcript | 100% | 0% | 0% | 100% | 6,719 |
| Keyword baseline | 77% | 28% | 0% | 81% | 294 |
| PCST default, before | 78% | 0% | 0% | 100% | 1,300 |
| **PCST default** | **100%** | **100%** | **0%** | **0%** | **2,322** |

A transcript carries every item but says nothing about status, so its status score is 0 by construction: the
next model has to work out from 6,700 tokens of chat what was agreed. The keyword baseline is the plain heuristic
anyone could write in an afternoon; it finds some items on dev and none on the holdout, whose wording avoids its
cue words.

## By status, on the holdout

| Status | Items | Carried | Right status | What the misses were labelled |
|---|---|---|---|---|
| confirmed | 24 | 100% | 100% | |
| accepted by use | 12 | 100% | **75%** | 3 had no tag |
| contested | 12 | 100% | 100% | |
| rejected | 24 | 100% | **92%** | 2 came out as unconfirmed |
| unacknowledged | 24 | 100% | 100% | |

The two kinds of miss go the safe way. An item with no tag or marked unconfirmed is something the next model is
told to check rather than act on; none of the misses claims an agreement the user never gave. But two rejections
the next model could propose again, and three things the user acted on that it would needlessly ask about.

## What PCST does now

After extracting the state, PCST reads the chat once more:

- **What the assistant said becomes items too.** Its suggestions, its answers to the user's questions, and its
  statements of fact ("the fire certificate limits the room to 120") are kept, so nothing it told the user is
  dropped. They are never presented as agreed.
- **The user's reply decides the status.** A yes confirms; a no rejects; pushback starts a debate, and the
  debate's last turn settles it or leaves it contested, with both sides' last words kept. A passing "Okay." before
  a new question is not a yes.
- **Acting on it counts, with the proof.** When a later user turn reports doing it, or builds the next ask on it,
  the item is accepted by use, and the turn that shows it is stored as evidence. Moving on without comment is not
  acceptance.
- **The next model is told.** Each handover line carries its tag, and the handover opens with what the tags mean:
  before relying on an unconfirmed or contested item, check with the user; never propose a rejected one again.
  The user's own words carry no tag.
- **The user can settle the rest.** `pcst review`, `pcst handoff --review` and a panel in the web app show the
  few unsettled items that matter most; each gets a confirm, a reject or a skip, and skipped ones travel as
  unconfirmed. See [continue in another model](../guides/handoff.md#check-what-was-never-settled).

## What it costs

- **Size.** The default handover is bigger, because the assistant's suggestions and answers are now carried:
  on Crosshand's main dev split 558 to 771 tokens on average, on the dev holdout 488 to 680. On a 128,000-token
  chat in the [scaling suite](scaling.md) it grows from about 2,100 to 3,700 tokens, still under 3% of the chat.
- **No facts lost by default.** Every key fact is still carried on every main split and at every chat length.
- **Under a token limit, a little less fits.** With a 512-token limit, the older benchmark's PCST conditions drop
  1 to 2 points, and Crosshand's state-only PCST on dev drops from 94% to 91%. Unanswered assistant items are
  packed last, so they're the first to go. Crosshand's dev holdout went the other way, from 87% to 90%.
- **Time.** About 1.4 seconds more on a 128,000-token chat.

## Limits

- **One author.** The same person wrote both packs and PCST. The holdout was written separately and sealed
  before PCST changed, but its phrasings come from the same head.
- **Templated chats.** Each construction appears in a few phrasings per pack. Real chats are messier: a yes
  buried in a long reply, a no that's only implied, an agreement given for part of a suggestion.
- **Behaviour is untested.** Whether a model actually checks before relying on an `[unconfirmed]` item, and
  avoids a `[rejected]` one, is the next thing to measure; the protocol's go / check / don't probes are mock until
  a model runs.
- **The user's own words are untagged.** The v1 answer key has no items the user stated themselves, so this
  doesn't affect the score, but under v1's rules an untagged user-stated item would count as unlabelled.

## Run it

```
crosshand agree --out results/agree-dev
crosshand agree --pack benchmark/crosshand/packs/agree-holdout-v1.yaml --out results/agree-holdout
```

Results from this page are in
[`benchmark/results/agree-*`](https://github.com/AK11105/portable-conversation-state-transfer/tree/main/benchmark/results):
`-before` and `-after` for each pack, with every item's label in `rows.jsonl`.

## A fix found by the outcome track (26 Dec 2026)

A real model run showed two misses on a tuned-on task: a "no" that came after an unrelated aside wasn't matched to
the suggestion it answered, and the assistant's next idea after a "no" was dropped because it wasn't worded as a
suggestion. Now a later yes or no that names the suggestion (two of its rarer words) answers it, and the assistant's
first idea after a "no" is kept as a suggestion. On the unseen agreement chats, run once after the fix: right status
97% (95% before), false agreement 0%, lost rejection 0% (8% before). The tuned-on chats stay at 100%.
