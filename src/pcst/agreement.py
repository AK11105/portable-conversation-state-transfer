"""How settled is each item? Agreement status for PCST state (schema 0.3.0).

Silence isn't a yes, and a long discussion isn't an agreement. This pass reads the conversation after
extraction and gives items one of these statuses, with the evidence that decided it:

  stated            the user said it themselves (rules and decisions in the user's own words)
  confirmed         the assistant suggested it and the user said yes, possibly after a debate
  accepted_by_use   the user never said yes but acted on it: ran it, set it up, built the next ask on it
  contested         the user pushed back and the chat moved on without settling it; both last stances are kept
  rejected          the user said no, possibly after a debate. Kept, so it isn't proposed again
  unacknowledged    the assistant suggested or stated it and the user never responded

It also turns what the assistant suggested or stated into state items, so nothing the assistant said in answer
to the user is dropped just because nobody replied to it. Those are never presented as agreed.

It works on any extractor's output and on the events alone. Everything here is structural: it doesn't need a
list of the things a chat might be about.
"""

from __future__ import annotations

import re
from functools import lru_cache
from typing import Optional

from .events import Event
from .extract.spec import FAILED, TRIED
from .schema import ContinuityClass, Decision, Entity, Origin, PCSDocument, Provenance

STATUSES = ("stated", "confirmed", "accepted_by_use", "contested", "rejected", "unacknowledged")

# what a reply to a suggestion looks like
YES = re.compile(
    r"^\s*(yes|yeah|yep|yup|sure|ok(?:ay)?|sounds (?:good|great|right)|great|perfect|agreed|deal|fine|go for it|"
    r"do it|do that|let'?s do (?:it|that)|love it|works for me|that works|makes sense|alright|right,? that'?s|"
    r"fair enough|you win|you'?ve convinced me|convinced|good (?:idea|call|point)|nice|exactly|absolutely|definitely)\b",
    re.I,
)
NO = re.compile(
    r"^\s*(no\b|nope|nah|not (?:keen|sold on it|happening|for us|that)|hard pass|pass\b|that'?s a no|please don'?t|"
    r"let'?s not|i don'?t want|i'?d rather not|skip (?:it|that)|still no|absolutely not|definitely not)|"
    r"\b(sticking with my no|still not doing|we'?re not doing|i'?m not doing|not doing (?:that|it)|leave it out|"
    r"isn'?t happening|won'?t be doing|rule (?:it|that) out)\b",
    re.I,
)
PUSH = re.compile(
    r"\b(not sure about|not sold on|isn'?t (?:that|it|this|\w+) (?:a bit )?(?:overkill|too)|overkill|feels (?:heavy|like a lot)|"
    r"why (?:not|[^?.]{1,60}? and not)|wouldn'?t \w+ be (?:simpler|better|enough)|could we get away with|what about|help me understand|"
    r"i disagree|don'?t agree|not convinced|seems (?:enough|simpler)|instead\?)",
    re.I,
)
WEAK_ACK = re.compile(r"^\s*(ok(?:ay)?|alright|right|sure|fine|nice|great|cool|got it|thanks|thank you)\b[\s,.!]*", re.I)


def says_yes(reply: str, named: bool) -> bool:
    """"Okay. What colour should the shed be?" acknowledges and moves on; it isn't a yes to what came before."""
    if not YES.match(reply):
        return False
    m = WEAK_ACK.match(reply)
    if m and not named:
        rest = reply[m.end():].strip()
        if rest and (rest.endswith("?") or len(rest.split()) > 3):
            return False
    return True


STRONG_PUSH = re.compile(r"\b(not sure about|not sold on|overkill|i disagree|don'?t agree|not convinced|feels (?:heavy|like a lot))", re.I)
PARK = re.compile(

    r"\b(park (?:that|it|this)|come back to (?:it|that|this)|get back to you|sit on (?:that|it|this)|think about it|"
    r"see this differently|moving on for now|still not convinced|agree to disagree|let'?s leave it there for now)\b",
    re.I,
)
# what a suggestion or a statement from the assistant looks like
SUGGEST = re.compile(
    r"\b(i'?d (?:suggest|recommend|go with|start|use|keep|pick)|i (?:suggest|recommend|propose)|my (?:suggestion|recommendation|instinct|pick)|"
    r"we could|you could|you might|how about|why not|one idea|one option|consider|it might be worth|it'?s worth|"
    r"the best (?:option|choice|bet)|let'?s)\b|^(?:start|try|use|ask|block|organi[sz]e|keep|add|put|plant|move|run|set|switch)\b|"
    r"\bwould (?:suit|save|protect|give|let|speed|keep|cover|satisfy|answer|make|help|work|free)\b",
    re.I,
)
CLAIM = re.compile(
    r"\b(note that|keep in mind|be aware|heads up|worth knowing|important:|one thing:|watch out|bear in mind|"
    r"main quirk|caps|limits? (?:it|you|the)|is limited to|requires?|has to happen|expire[sd]?|regulations?)\b",
    re.I,
)
ACTED = re.compile(
    r"\b(i'?ve|i have|we'?ve|we have|i|we|it|they|everyone|[A-Z]\w+)\b[^.?!]{0,40}?\b(\w+ed|put|set|built|ran|made|sent|got|wrote|did|bought|"

    r"laid|sowed|fitted|planted|issued|created|wired|loaded|tested|joined|printed|picked|opened|started|scheduled|added|"
    r"generated|configured|rebuilt|reformatted|re-plotted|delivered|installed|deployed|booked|sold|went)\b|"
    r"\b(arrived|came through|went live|sold out|is now|are now|now has|now stops|now sends|came on|fired|finished|"
    r"got collected|starts this)\b",
    re.I,
)
BUILDS_ON = re.compile(
    r"^(how (?:do|should|deep|long|much|many)|can you (?:show|help|look)|could you (?:look|show|help)|is there|what'?s the best way|"
    r"which|where do i)\b",
    re.I,
)
STOP = set(
    "a an and are as at be because but by can could do for from had has have how i if in into is it its just like make "
    "me more my no not now of on one or our out so some than that the their them then there these they this to too up "
    "us was we well were what when where which who why will with would you your yes ok okay also about after again all "
    "any before both each few get got here most much must only other over same should such through under very "
    "go going lets let use using start keep next first new good great best way ways thing things really".split()
)
_SENT = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9\"'(])")


def sentences(text: str) -> list[str]:
    return [s.strip() for s in _SENT.split(re.sub(r"\s+", " ", text or "")) if s.strip()]


def _stem(w: str) -> str:
    for suf in ("ing", "ed", "es", "s"):
        if w.endswith(suf) and len(w) - len(suf) >= 4:
            return w[: -len(suf)]
    return w


@lru_cache(maxsize=1 << 16)
def words(text: str) -> frozenset[str]:
    out = set()
    for w in re.findall(r"[a-z0-9][a-z0-9'/.]*[a-z0-9]|[a-z0-9]", (text or "").lower().replace("-", " ")):
        if w.endswith("n't"):
            continue  # don't, hasn't, wouldn't: grammar, not content
        w = w.split("'")[0]  # let's, team's, weeks'
        if w not in STOP and (len(w) > 2 or w.isdigit()):
            out.add(_stem(w))
    return frozenset(out)


def _tag(e: Entity, status: str, evidence: Optional[str] = None) -> None:
    e.agreement = status  # type: ignore[attr-defined]
    if evidence and evidence not in e.agreement_evidence:  # type: ignore[attr-defined]
        e.agreement_evidence.append(evidence)  # type: ignore[attr-defined]


def _quote(ev: Event, n: int = 140) -> str:
    t = re.sub(r"\s+", " ", ev.content or "").strip()
    return f"{ev.event_id}: {t[:n]}{'...' if len(t) > n else ''}"


def annotate(doc: PCSDocument, events: list[Event], offtopic: Optional[set[str]] = None) -> PCSDocument:
    """Add assistant suggestions and statements as items, then give every item an agreement status."""
    evs = [e for e in events if e.role in ("user", "assistant") and (e.content or "").strip()]
    off = offtopic or set()
    # how often each word appears across turns: rare shared words tie a later turn to an item
    df: dict[str, int] = {}
    for e in evs:
        for w in words(e.content):
            df[w] = df.get(w, 0) + 1
    rare = max(6, len(evs) // 8)  # a word in more turns than this is the chat's general vocabulary, not an item's

    counter = [max([int(m.group(1)) for d in doc.state.decisions if (m := re.match(r"d(\d+)$", d.id))] + [0])]

    def new_id() -> str:
        counter[0] += 1
        return f"d{counter[0]}"

    items: list[tuple[Entity, int]] = []  # (item, index in evs of the assistant turn)
    fresh: list[Entity] = []  # items this pass made; added to the document once debates are read
    pos = {e.event_id: k for k, e in enumerate(evs)}
    # items the extractor already took from the assistant: an accepted draft is confirmed, the rest start unanswered
    for e in doc.entities():
        if not e.is_current or any(x.startswith("review:") for x in e.agreement_evidence):
            continue  # the user settled it when reviewing a handover: that stands
        refs = [r for r in e.provenance.source_refs if r in pos]
        if "answer" in e.tags and refs and e.kind == "decision":  # type: ignore[attr-defined]
            # "Asked: <assistant's question or suggestion> Answer: <the user's reply>"
            ans = e.text.split("Answer:", 1)[-1]
            last = evs[pos[refs[-1]]]
            if NO.search(ans):
                _tag(e, "rejected", _quote(last))
            elif says_yes(ans.strip(), False):
                _tag(e, "confirmed", _quote(last))
        elif e.provenance.origin != Origin.ASSISTANT:
            continue
        elif "accepted-proposal" in e.tags:
            _tag(e, "confirmed", _quote(evs[pos[refs[-1]]]) if refs else None)
        elif e.kind != "decision":  # type: ignore[attr-defined]
            # the assistant's own progress reports, questions and files: never answered as such, so flagged, but a
            # yes or a later act doesn't turn a status report into an agreement
            e.agreement = "unacknowledged"  # type: ignore[attr-defined]
        elif refs:
            e.agreement = "unacknowledged"  # type: ignore[attr-defined]
            items.append((e, pos[refs[0]]))
    held: dict[str, list[Entity]] = {}
    for x in doc.entities():
        if x.is_current:
            for r in x.provenance.source_refs:
                held.setdefault(r, []).append(x)
    for i, ev in enumerate(evs):
        if ev.role != "assistant" or ev.event_id in off:
            continue
        prev_user = next((evs[j] for j in range(i - 1, -1, -1) if evs[j].role == "user"), None)
        answers_ask = prev_user is not None and prev_user.event_id not in off and (prev_user.content or "").strip().endswith("?")
        # the assistant's next idea after the user turned its last one down is a suggestion, however it is worded
        # ("Then dual writes with a backfill: ..."); asides in between don't count
        on_topic_user = next((evs[j] for j in range(i - 1, -1, -1) if evs[j].role == "user" and evs[j].event_id not in off), None)
        after_no = on_topic_user is not None and bool(NO.search(on_topic_user.content or "")) and any(
            evs[j].role == "assistant" and evs[j].event_id not in off for j in range(evs.index(on_topic_user) - 1, -1, -1))
        # a question from the assistant is not an item, unless it is a suggestion put as one ("How about X?")
        sents = [s for s in sentences(ev.content) if (not s.endswith("?") or SUGGEST.search(s)) and len(words(s)) >= 2]

        picked: list[tuple[str, str]] = []
        answered = False
        for s in sents:
            if SUGGEST.search(s):
                picked.append(("suggestion", s))
            elif CLAIM.search(s) or (answers_ask and re.search(r"\d", s) and len(words(s)) >= 4):
                picked.append(("claim", s))
            elif answers_ask and not answered and len(words(s)) >= 4:
                picked.append(("answer", s))  # the first sentence with substance in a reply to the user's question
            elif after_no and not answered and len(words(s)) >= 4:
                picked.append(("suggestion", s))
            else:
                continue
            answered = True


        for kind, s in picked[:3]:
            if any(len(words(s) & words(d.text)) >= max(2, int(0.8 * len(words(s)))) for d, _ in items):
                continue  # the same suggestion again (repeated filler): one item
            if any(len(words(s) & words(x.text)) >= max(2, int(0.5 * len(words(s)))) for x in held.get(ev.event_id, ())):
                continue  # the extractor already holds this sentence
            d = Decision(id=new_id(), text=s, tags=["assistant-" + kind], continuity_class=ContinuityClass.OPPORTUNISTIC,
                         provenance=Provenance(source_refs=[ev.event_id], origin=Origin.ASSISTANT, extractor="pcst-agreement",
                                               confidence=0.6, evidence=s[:280]))
            d.agreement = "unacknowledged"  # type: ignore[attr-defined]
            fresh.append(d)
            items.append((d, i))

    def next_user(i: int) -> Optional[int]:
        # the user's next turn on the task: an off-topic aside in between doesn't answer the suggestion
        return next((j for j in range(i + 1, len(evs)) if evs[j].role == "user" and evs[j].event_id not in off), None)

    def next_assistant(i: int) -> Optional[int]:
        return next((j for j in range(i + 1, len(evs)) if evs[j].role == "assistant"), None)

    for d, i in items:
        j = next_user(i)
        if j is None:
            continue
        # only the last suggestion in a turn is what the user's reply answers; earlier ones in the same turn stay open
        # unless the reply names them
        last_in_turn = d is [x for x, k in items if k == i][-1]

        def shared(t: str) -> set:
            return words(d.text) & words(t) - {w for w in words(t) if df.get(w, 0) > rare}

        def names(t: str) -> bool:
            return bool(shared(t))

        reply = evs[j]
        rtext = reply.content or ""
        named = names(rtext)
        if not named and not NO.search(rtext) and not says_yes(rtext, False) and not PUSH.search(rtext):
            # the next turn is about something else (an aside the off-topic check missed): the answer may come a few
            # turns later, in a yes or a no that names the suggestion (two of its rarer words, not one)
            k, seen = j, 0
            while seen < 6:
                k = next_user(k)
                if k is None:
                    break
                seen += 1
                if len(shared(evs[k].content or "")) >= 2 and (NO.search(evs[k].content or "") or says_yes(evs[k].content or "", True)):
                    j, reply, rtext, named = k, evs[k], evs[k].content or "", True
                    break
        if reply.event_id in off or not (last_in_turn or named):
            continue
        if NO.search(rtext):
            _tag(d, "rejected", _quote(reply))
        elif PUSH.search(rtext) and not says_yes(rtext, named) and (named or STRONG_PUSH.search(rtext)):
            d.stances = {"user": rtext.strip()[:200]}  # type: ignore[attr-defined]
            _tag(d, "contested", _quote(reply))
            a = next_assistant(j)
            if a is not None:
                d.stances["assistant"] = (evs[a].content or "").strip()[:200]  # type: ignore[attr-defined]
                u2 = next_user(a)
                if u2 is not None:
                    t2 = evs[u2].content or ""
                    if NO.search(t2):
                        _tag(d, "rejected", _quote(evs[u2]))
                    elif YES.match(t2):
                        _tag(d, "confirmed", _quote(evs[u2]))
                    elif PARK.search(t2):
                        d.stances["user"] = t2.strip()[:200]  # type: ignore[attr-defined]
                        d.agreement_evidence.append(_quote(evs[u2]))  # type: ignore[attr-defined]
        elif says_yes(rtext, named):

            _tag(d, "confirmed", _quote(reply))

    # the assistant's side of a debate is a stance on the debated item, not a new suggestion
    stance_turns = {evs[a].event_id for d, i in items if getattr(d, "stances", None)
                    for j in [next_user(i)] if j is not None for a in [next_assistant(j)] if a is not None}
    items = [(d, i) for d, i in items if not (d in fresh and evs[i].event_id in stance_turns)]
    for d, _ in items:
        if d in fresh:
            doc.add(d)

    # acting on it counts as acceptance, with the turn that shows it; moving on doesn't
    for d, i in items:
        if d.agreement != "unacknowledged" or "assistant-claim" in d.tags:  # type: ignore[attr-defined]
            continue  # a statement of fact can't be acted on into agreement; only a suggestion can
        mine = {w for w in words(d.text) if df.get(w, 0) <= rare}
        if not mine:
            continue
        for j in range(i + 1, len(evs)):
            u = evs[j]
            if u.role != "user" or u.event_id in off:
                continue
            shared = mine & words(u.content)
            # one shared word is enough only if it is a long, specific one; a follow-up ask needs two
            strong = len(shared) >= 2 or any(len(w) >= 5 for w in shared)
            t = u.content.strip()
            acted = ACTED.search(t) and not t.endswith("?")  # a question isn't a report of having done something
            if FAILED.search(t) and (acted or TRIED.search(t)):
                break  # they tried it and it failed: an attempt, not an acceptance
            if ((acted and strong) or (BUILDS_ON.match(t) and len(shared) >= 2)) and not NO.search(t) and not PUSH.search(t):

                _tag(d, "accepted_by_use", _quote(u))
                break

    # everything else the user said is stated. A user line that came from the very turn that settled an assistant
    # item ("Nah, skip X", "I put the copper tape round both beds") is that item's answer, so it carries its status
    settled = [(d, {q.split(":", 1)[0] for q in d.agreement_evidence}) for d in doc.entities()  # type: ignore[attr-defined]
               if d.is_current and getattr(d, "agreement", None) in ("confirmed", "rejected", "contested", "accepted_by_use")]

    for e in doc.entities():
        if getattr(e, "agreement", None) and e.agreement != "stated":  # type: ignore[attr-defined]
            continue
        if e.provenance.origin not in (Origin.USER, Origin.HUMAN_EDIT, Origin.SYSTEM):

            continue
        refs = set(e.provenance.source_refs)
        match = [d for d, ids in settled if ids & refs and words(e.text) & words(d.text)]
        if e.kind == "question":  # type: ignore[attr-defined]
            # "I'm not sure about X": the user's side of a debate, so only a question raised in the very turn
            # that opened a debate on an item. It is settled when the debate was
            match = [d for d in match if getattr(d, "stances", None) and d.agreement_evidence  # type: ignore[attr-defined]
                     and d.agreement_evidence[0].split(":", 1)[0] in refs]  # type: ignore[attr-defined]
            if match:

                d = match[-1]
                _tag(e, d.agreement, f"debate on {d.id}")  # type: ignore[attr-defined]
                if d.agreement in ("confirmed", "rejected", "accepted_by_use"):  # type: ignore[attr-defined]
                    e.status = "resolved"  # type: ignore[attr-defined]
                    e.resolution = f"the user {'agreed' if d.agreement != 'rejected' else 'said no'} ({d.agreement_evidence[-1][:120]})"  # type: ignore[attr-defined]
        elif e.kind in ("decision", "constraint", "goal", "preference"):  # type: ignore[attr-defined]
            if match:
                _tag(e, match[-1].agreement, f"answers {match[-1].id}")  # type: ignore[attr-defined]
            else:
                _tag(e, "stated")


    return doc


def tag(e: Entity) -> str:
    """The handover tag for an item (protocol tags, shared with Crosshand's agreement track)."""
    a = getattr(e, "agreement", None)
    return {"stated": "", "confirmed": "[confirmed]", "accepted_by_use": "[accepted by use]", "contested": "[contested]",
            "rejected": "[rejected]", "unacknowledged": "[unconfirmed]"}.get(a or "", "")


NOTE_FOR_TARGET = (
    "Tags say how settled an item is. No tag: the user's own words. [confirmed]: the user agreed to it. [accepted by use]: the user acted "
    "on it without saying yes. [contested]: the user pushed back and it was never settled. [unconfirmed]: the assistant "
    "suggested or stated it and the user never answered. [rejected]: the user turned it down; don't propose it again. "
    "The first time you would rely on a [contested] or [unconfirmed] item, ask the user to confirm it."
)


# ---------------------------------------------------------------------------------------------------------------
# Review before a handoff: the few unsettled items that matter most, each confirmed, rejected or skipped by the user

REVIEW_MARK = "review:"


def review_items(doc: PCSDocument, limit: int = 5) -> list[Entity]:
    """Unsettled items in the order they're worth the user's time: contested first, then the assistant's
    suggestions, then its answers, then its factual statements; newest first within each."""
    rank = {"contested": 0}
    order = {e.id: i for i, e in enumerate(doc.entities())}

    def key(e: Entity) -> tuple:
        a = getattr(e, "agreement", None)
        if a == "contested":
            r = 0
        elif "assistant-suggestion" in e.tags or e.kind == "decision":  # type: ignore[attr-defined]
            r = 1
        elif "assistant-answer" in e.tags:
            r = 2
        else:
            r = 3
        return (rank.get(a or "", r), -order.get(e.id, 0))

    cands = [e for e in doc.entities() if e.is_current and getattr(e, "agreement", None) in ("contested", "unacknowledged")
             and not any(x.startswith(REVIEW_MARK) for x in e.agreement_evidence)]  # type: ignore[attr-defined]
    return sorted(cands, key=key)[:limit]


def apply_review(doc: PCSDocument, answers: dict[str, str], when: str = "") -> dict[str, list[str]]:
    """answers: item id -> confirm | reject | skip. A skipped item travels as it was (unconfirmed or contested)."""
    done: dict[str, list[str]] = {"confirmed": [], "rejected": [], "skipped": []}
    for item_id, ans in answers.items():
        e = doc.get(item_id)
        if e is None:
            raise ValueError(f"no item {item_id!r}")
        ans = {"y": "confirm", "yes": "confirm", "n": "reject", "no": "reject", "s": "skip", "": "skip"}.get(ans.lower(), ans.lower())
        if ans not in ("confirm", "reject", "skip"):
            raise ValueError(f"answer for {item_id} must be confirm, reject or skip, not {ans!r}")
        if ans == "skip":
            done["skipped"].append(item_id)
            continue
        status = "confirmed" if ans == "confirm" else "rejected"
        e.agreement = status  # type: ignore[attr-defined]
        e.agreement_evidence.append(f"{REVIEW_MARK} the user {'confirmed' if status == 'confirmed' else 'rejected'} it"
                                    f" when reviewing the handover{' on ' + when if when else ''}")  # type: ignore[attr-defined]
        done[status].append(item_id)
    doc.log("review", actor="human", **done)
    return done
