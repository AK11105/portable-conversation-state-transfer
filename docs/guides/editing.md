# Review and fix the state

Extraction is never perfect, so PCST makes the state easy to check and correct, and treats your corrections as
the truth from then on.

## Look at it

```bash
pcst state pricing            # current state, with ids
pcst state pricing --all      # include superseded items
pcst history pricing          # every version
pcst diff pricing 2 4         # what changed between two versions
```

```text
## Hard constraints (must be followed)
- `c1` Never retry a hard decline (do_not_honor, stolen_card, lost_card, closed_account) _(protected)_
- `c2` Keep answers short; bullet points are fine _(soft: a preference)_

## Open questions and blockers
- `q1` Do we store the customer's timezone? _(protected, open, blocking, waiting on data team)_
```

## Fix it

```bash
pcst edit pricing add constraint "Prices must stay in INR"
pcst edit pricing add constraint "Prefer round numbers" --strength soft
pcst edit pricing add question "Does legal need to approve the copy?" --blocking
pcst edit pricing add decision "Annual plan at 10x monthly" --supersedes d2
pcst edit pricing set p3 --status done
pcst edit pricing set c1 --text "Never retry a hard decline or a fraud flag"
pcst edit pricing confirm d1
pcst edit pricing rm g4
```

Or do the same in [`pcst ui`](web-ui.md), or ask the model through [MCP](../MCP.md) (*"mark the RetryLedger done
in pcst"*).

Every edit is a new version, recorded as yours. Items you add, change or confirm are marked **confirmed**, and
they survive later captures: when PCST re-reads the chat after you continue it, your version of an item wins over
a fresh extraction of the same thing.

## Superseding instead of deleting

When a decision changes, add the new one with `--supersedes OLD_ID` rather than deleting the old one. The old
decision stays in the history marked superseded, the handoff shows only the current one, and the next model
won't bring the old option back as if it were still on the table.
