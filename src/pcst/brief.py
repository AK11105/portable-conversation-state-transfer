"""A handover written for the model that reads it: instructions first, turned-down options fenced off, the word-for-word
rest in an appendix.

The section renderer lists the state by kind, with ids, confidence and provenance on every line. That is good for a
person auditing a handover and hard for a model to act on: a small model given it did worse than one given the raw
chat (outcome track, 26 Dec 2026). This renderer carries exactly the same items and the same verbatim residue, so
nothing the user said is lost, but writes them as a brief:

  1. the task (the user's goals)
  2. what the result must do: hard rules, the user's current decisions and changes, what they agreed to, facts
  3. what not to do: suggestions the user turned down, options they ruled out, things that were tried and failed
  4. the current code, latest version only
  5. what is still open or unconfirmed
  6. an appendix: everything else, word for word, marked as background that the lists above override

Items that share no rarer word with the task (the goals, the rules, the facts and the code) are moved from the lists
into the appendix under their own heading, so an aside like "my dentist wants me to come in twice a year" doesn't sit
among the requirements. They still travel.

Variants, for the outcome track's comparison (style="brief", "brief+repeat", "brief+tail" or "chat"):
  repeat  ends with a short checklist of the requirements and the do-nots, right before the user's next message
  tail    keeps the last few turns in their original wording, after the brief
  chat    no lists: the task's own turns word for word in order, then the do-not list, then the appendix
"""

from __future__ import annotations

import re
from typing import TYPE_CHECKING, Any, Optional

if TYPE_CHECKING:  # pragma: no cover
    from .compile import TransferPlan

_WORD = re.compile(r"[a-z0-9][a-z0-9_'\-]*")
_COMMON = set(
    "the a an and or but if then so of to in on at for with from by as is are was were be been it this that these those "
    "i you we they he she my your our their me us them do does did done have has had can could should would will just "
    "also not no yes okay ok please thanks one two first next last more less very really like want need make let get "
    "use used using about what which who when where why how all any some each every other into out up down over only "
    "same than too here there now".split()
)


def _stem(w: str) -> str:
    for suf in ("ing", "es", "s", "ed"):
        if len(w) > len(suf) + 3 and w.endswith(suf):
            return w[: -len(suf)]
    return w


def _words(text: str) -> set[str]:
    return {_stem(w.strip("'-")) for w in _WORD.findall(text.lower()) if len(w) > 2 and w not in _COMMON}


def _plain(e: Any) -> str:
    text = e.text.strip() if "in-chat-code" in e.tags else " ".join(e.text.split())
    rej = getattr(e, "rejected_alternatives", None)
    if rej:
        text += f" (not: {'; '.join(rej)})"
    if e.provenance.origin.value == "assistant":
        # how settled the assistant's idea is, in the protocol's tags: [confirmed], [accepted by use], [unconfirmed] ...
        from .agreement import tag

        t = tag(e)
        if t:
            text = f"{t} {text}"
    return text


def _is_code(e: Any) -> bool:
    return e.kind == "artifact" and "in-chat-code" in e.tags  # type: ignore[attr-defined]


def brief_text(plan: "TransferPlan", style: str = "brief", tail_turns: int = 6, events: Optional[list] = None) -> str:
    from .compile import section_of

    items = [pi.entity for v in plan.sections.values() for pi in v]
    goals = [e for e in items if e.kind == "goal"]  # type: ignore[attr-defined]
    core = goals + [e for e in items if (e.kind == "constraint" and getattr(e, "strength", "") == "hard")  # type: ignore[attr-defined]
                    or e.kind == "fact" or _is_code(e)]  # type: ignore[attr-defined]
    vocab: set[str] = set()
    for e in core:
        vocab |= _words(e.text)
    # the task's words, not the chat's: a word in many items is general vocabulary
    df: dict[str, int] = {}
    for e in items:
        for w in _words(e.text):
            df[w] = df.get(w, 0) + 1
    common = {w for w, n in df.items() if n > max(3, len(items) // 4)}
    vocab -= common

    def on_task(e: Any) -> bool:
        if "off-topic" in e.tags:
            return False  # the extractor already judged the exchange a digression
        if e in goals or _is_code(e) or e.kind in ("fact", "attempt"):  # type: ignore[attr-defined]
            return True
        if e.provenance.origin.value == "user" and not e.text.rstrip().endswith("?") and (
                e.kind == "decision" or (e.kind == "constraint" and getattr(e, "strength", "") == "hard")):  # type: ignore[attr-defined]
            return True  # a rule or a decision the user stated
        shared = _words(e.text) & vocab
        # something the assistant said that nobody answered needs more than one word in common with the task
        return len(shared) >= (2 if section_of(e) in ("unconfirmed", "contested") else 1)

    must: list[str] = []
    dont: list[str] = []
    code: list[str] = []
    open_: list[str] = []
    asides: list[str] = []
    goal_texts = {" ".join(g.text.split()).lower() for g in goals}
    for e in items:
        kind = e.kind  # type: ignore[attr-defined]
        if kind == "goal" or (kind != "goal" and " ".join(e.text.split()).lower() in goal_texts):
            continue  # the goal once, under the task
        sec = section_of(e)
        text = _plain(e)
        if not on_task(e):
            asides.append(f"- {text}")
            continue
        if sec == "rejected":
            dont.append(f"- Don't: {text}")
        elif kind == "attempt":
            dont.append(f"- Tried and failed, don't repeat: {text}")
        elif _is_code(e):
            code.append(text)
        elif kind == "artifact":
            must.append(f"- File: {text}")
        elif sec in ("unconfirmed", "contested") or kind == "question":
            label = {"contested": "Argued, never settled", "question": "Open question"}.get(sec if sec == "contested" else kind,
                                                                                         "Suggested, never answered")
            open_.append(f"- {label}: {text}")
        elif kind == "constraint" and getattr(e, "strength", "") != "hard":
            must.append(f"- Preferably: {text}")
        elif kind == "decision" and "change" in e.tags:
            must.append(f"- Changed: {text} (this replaces what was said before)")
        else:
            must.append(f"- {text}")
        for alt in getattr(e, "rejected_alternatives", None) or []:
            dont.append(f"- Don't: {alt} (ruled out)")

    if style.startswith("chat") and events:
        # the task's own turns, as they were, in order; everything else follows in the appendix
        keep_ids = {r for e in items if on_task(e) and section_of(e) not in ("unconfirmed", "contested")
                    for r in e.provenance.source_refs}
        first_user = next((ev for ev in events if ev.role == "user"), None)
        if first_user is not None:
            keep_ids.add(first_user.event_id)
        lines = ["This is the part of an earlier conversation that is about the task, in its original words and order. "
                 "Asides are left out here and kept at the end. Later turns override earlier ones."]
        lines.append("")
        for ev in events:
            if ev.event_id in keep_ids and ev.role in ("user", "assistant"):
                lines.append(f"{ev.role.capitalize()}: {(ev.content or '').strip()}")
                lines.append("")
        if dont:
            lines += ["## The user turned these down or they failed; don't use them"] + dont + [""]
        lines += ["## Appendix: the rest of the conversation, for reference only"]
        if asides:
            lines += asides
        r = plan.residue
        if r is not None and r.excerpts:
            lines.append(r.render())
        return "\n".join(lines)

    out = ["This is a handover of a task from an earlier conversation. Do the task exactly as written below. The lists "
           "are the current state: where the conversation in the appendix says something different, the lists win."]
    if plan.restrictions:
        out += ["", "## Restrictions"] + [f"- {r}" for r in plan.restrictions]
    if goals:
        out += ["", "## The task"] + [f"- {_plain(e)}" for e in goals]
    if must:
        out += ["", "## The result must do all of this"] + must
    if dont:
        out += ["", "## Do not do any of this"] + dont
    if code:
        out += ["", "## The code as it is now (latest version; change it to meet the lists above)"] + code
    if open_:
        out += ["", "## Not settled (check with the user before relying on these)"] + open_
    if plan.conflicts:
        out += ["", "## Unresolved conflicts (ask the user)"] + [f"- {c}" for c in plan.conflicts]
    out += ["", "## Appendix: background, for reference only (the lists above override it)"]
    if asides:
        out += ["", "### Other things said in the conversation, probably unrelated to the task"] + asides
    r = plan.residue
    if r is not None and r.excerpts:
        out += ["", "### The rest of the conversation, word for word"]
        out.append(r.render())
    if r is not None and r.dropped:
        out += ["", "### Left out to fit the size limit",
                f"- {len(r.dropped)} parts of the conversation (events {', '.join(x.event_id for x in r.dropped[:40])}"
                f"{' ...' if len(r.dropped) > 40 else ''}); ask the user if one of them matters"]
    if "tail" in style and events:
        last = [e for e in events if e.role in ("user", "assistant")][-tail_turns:]
        out += ["", "## The last turns of the conversation, as they were"]
        out += [f"{e.role.capitalize()}: {(e.content or '').strip()}" for e in last]
    if "repeat" in style and (must or dont):
        out += ["", "## Before you answer, check every item:"] + [m.replace("- ", "- [ ] ", 1) for m in must + dont]
    return "\n".join(out)
