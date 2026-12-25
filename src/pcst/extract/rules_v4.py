# Frozen copy of rules-v4 (25 Dec 2026), kept for before-and-after comparisons. Do not edit.
"""Deterministic rule-based extractor (TDS 10.3).

Reads events in order and maintains state as it goes, so the same code does full extraction and
incremental updates (pass `base=` an existing document).

It is intentionally simple and inspectable: cue lexicons over sentences, user turns carry authority,
assistant turns add confirmation and recap structure. Every entity it creates carries the sentence it
came from as evidence, the event id, its origin role and a confidence that reflects how explicit the
cue was. It needs no network and no API key, so it is the default extractor and the one the offline
benchmark uses. The LLM extractor (pcst.extract.llm) is the higher-recall path.

rules-v3 (25 Dec 2026) changes, all structural rather than new cue words where possible:
  * text addressed to AI systems inside pasted or tool content is removed before anything is read
    (pcst.governance.strip_injections), so it can't become state, an artifact or a verbatim turn
  * an assistant sentence claiming the user agreed to something ("as you agreed ...") is not evidence
  * a short user turn is kept whole: the sentence with the cue plus the reason or detail around it
  * an assistant question answered by the next user turn is kept as a settled answer; one never answered
    stays an open question
  * a user accepting a short assistant draft keeps the draft verbatim
  * off-topic exchanges (no shared vocabulary with the task, or an explicit "unrelated, but") are demoted:
    their items can't become hard constraints and are packed last
  * a few generic change, blocker and rule phrasings ("switching to", "can't ... until", "no exceptions")

rules-v4 (25 Dec 2026), from a breakdown of what rules-v3 missed on the dev chats and the first scaling pack
(nearly every miss was a sentence no cue matched, not a budget cut):
  * an assistant question with one content word ("Who is officiating?") still counts, when it ends the turn
  * plain commitments are decisions: "let's book ...", "we'll have ...", and short definite statements of the
    current choice ("Dinner will be ...", "The colour scheme is ...")
  * reversals worded as "drop that", "make the X ...", "not using X any more", "it's X now", "send X to"
  * rules worded as limits without rule words: "keep the total budget under 18,000 euros", "no music after
    10:30", "nothing may ...", "can't run longer than", "nobody posts ...", sentence-initial "No X ...",
    "for more than", "a retry limit of three, no more", "needs a second reviewer"
  * "I want / we need ..." from the user is kept as a soft constraint
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Iterable, Optional

from ..events import Event
from ..governance import strip_injections
from ..schema import (
    ContinuityClass,
    Artifact,
    Capability,
    Constraint,
    Decision,
    Dependency,
    Entity,
    Goal,
    Origin,
    PCSDocument,
    Preference,
    ProgressItem,
    Provenance,
    Question,
    TransferRestriction,
    new_document,
)

EXTRACTOR_ID = "rules-v4"

# --------------------------------------------------------------------------- lexicons

HARD_CUES = re.compile(
    r"\b(must|must not|mustn't|never|non-negotiable|hard (cap|rule|limit|constraint|requirement)|"
    r"has to|have to|needs? to stay|not allowed|off-limits|off limits|can't go over|cannot exceed|"
    r"under no circumstances|always|only (?:look|use|go|peer|on-prem)|no \w+[- ]?\w* ever|ever\.|"
    r"at most|maximum|max\b|no more than|beyond \d|zero downtime|important:|rule[s]? from|"
    r"(?:is|are) (?:a )?hard|nothing older|don't write|do not write|don't port|no black-box|"
    r"must never|can only|only (?:go|be sent) to|stays on-prem|everything stays|until then no|"
    r"can'?t install|cannot install|no outbound|nothing that calls out|we can'?t use|only ever|"
    r"no exceptions?|not negotiable|isn'?t negotiable|absolutely (?:no|nothing|not)|nothing with|"
    r"can'?t (?:have|be|go|cost) (?:more|over|above|higher|heavier|longer)|anything (?:heavier|more|above|over|past|beyond|longer|older)|"
    r"needs? (?:my|a|an|two|one|the|our)(?: [\w-]+){0,2} (?:sign-?off|sign off|approval|approvers?|reviewers?|reviews?)|requires? (?:that|a|an|two)|only if|"
    r"keep (?:it|this|them|the \w+) (?:under|below|within)|(?:under|below|within|at most|up to|over|above) (?:₹|\$|€|£|rs\.? ?)\s?\d|"
    r"keep (?:the |our |this |that )?(?:[\w-]+ ){0,4}(?:under|below|within)\b|"
    r"(?:under|below|within|at most|no more than|up to) [\d][\d,.]*\s?(?:k\b)?\s?(?:euros?|dollars?|pounds?|rupees?|usd|eur|gbp|inr)\b|"
    r"\bno\b[^.]{0,40}\b(?:after|before|past) \d|\bno\b[^.]{0,40}\b(?:longer|more|later|earlier|bigger|heavier|older) than\b|"
    r"nothing (?:may|can|should|is allowed to)\b|can'?t (?:run|take|last) (?:\w+ )?(?:longer|more|over)|"
    r"\b(?:can'?t|cannot|mustn'?t)\b[^.]{0,50}\bmore than\b|\bno more[.!]?$|\blimit of\b|curfew)",
    re.I,
)
NEG_ACTION = re.compile(
    r"\b(can'?t|cannot|won'?t|isn'?t|aren'?t|not to be|nobody|no one|don'?t|do not|doesn'?t|does not|please don'?t|never|not)\b"
    r"[^.]{0,40}?\b(claim|push|pushes|touch|touching|grow|exceed|go over|send|share|process|processed|install|retry|tune|do|want|allow|take|"
    r"refactor|refactoring|rewrite|rewriting|move|deploy|merge|ship|show|include|use|permit|leave|cross|delete|change|"
    r"post|posts|sand|sands|replace|replaces|paint|paints|book|books|pay|pays|store|stores|"
    r"an option|allowed|permitted)\b",
    re.I,
)
REQUIREMENT = re.compile(
    r"\b(needs? to be|has to be|have to be|must be|should never|only if|only go|ground rule|ceiling (?:for|is)|"
    r"limit is|budget is|cap is|capped at|no more than|at least|first,? only|before anything|is minimal|be minimal)\b",
    re.I,
)
HARD_EXCLUDE = re.compile(
    r"\b(i always|might have to|may have to|would have to|you have to admit|i don'?t remember|don'?t know|not sure|"
    r"i can'?t see|can'?t check|doesn'?t (?:say|mention))\b",
    re.I,
)
NO_START = re.compile(r"^(?:and |so |but )?(?:absolutely )?no (?!worries|problem|idea|rush|thanks|need\b|way\b|clue|one\b|doubt)[\w-]+", re.I)
WANT_NEED = re.compile(r"^(?:i|we) (?:really )?(?:want|need)\b(?! (?:to know|help|you to (?:help|explain|tell)))", re.I)
DIET = re.compile(r"\b(vegetarian|vegan|allergic|allergy|halal|kosher|gluten[- ]free|lactose)\b", re.I)
LABEL_CARRY = re.compile(r"\b(constraint|rule[s]?|requirement|non-negotiable|important)\b\s*(from [^:]+)?:", re.I)
ANAPHORIC = re.compile(r"^(?:(that'?s|this is|it'?s|that is|decision made|final)\b[^.]{0,30}|[a-z]+ it)[.!]?$", re.I)
CONTINUATION = re.compile(r"^(until then|until that|otherwise|in that case|which means)\b", re.I)
ACCEPT = re.compile(
    r"^(yes|yeah|yep|sure|correct|perfect|great|good|nice|love it|sounds good|that (?:\w+ )?sounds good|"
    r"that works|looks good|ok(?:ay)?|let'?s use that|go ahead|yes,? go for it|that'?s (?:the one|it|perfect)|"
    r"approved|tested|using that)\b",
    re.I,
)
PROPOSAL = re.compile(
    r"\b(i'?d (?:suggest|start|try|recommend|go with)|i recommend|tentative|plan(?: outline)?:|new order:|reordered:|"
    r"natural structure|i'?d build)\b",
    re.I,
)
SOFT_CUES = re.compile(r"\b(prefer|ideally|if possible|i like|i'd like|would be nice|rather)\b", re.I)
PRIORITY_OVER = re.compile(r"\b(accuracy|quality|correctness|safety|privacy|cost|speed|latency)\b[^.]{0,40}\bover\b", re.I)
PRIORITY_MORE = re.compile(r"\bcare about (\w+) (?:far |much )?more than\b", re.I)

PREFERENCE_CUES = re.compile(
    r"\b(short answers?|keep (?:your )?answers short|bullet points|concise|no essays|formal academic|"
    r"no first person|i prefer you|i like short|read these on my phone|answer(?:s)? short|to the point|"
    r"keep (?:it|answers|responses|replies) (?:short|brief|tight)|between meetings)\b",
    re.I,
)

DECISION_CUES = re.compile(
    r"\b(let'?s go with|let'?s use|let'?s do|let'?s write|let'?s just use|let'?s base|let'?s lead|we'?ll go with|we'?ll use|"
    r"we'?ll do|we'?ll report|we'?ll keep|we'?ll ship|we decided|decision made|that'?s decided|that'?s final|go with|"
    r"is our \w+ going forward|\w+ it is[.!]?$|skip the|use that|let'?s keep|switch (?:all|to|the)|i switched to|"
    r"should (?:describe|use|say|be written)|i want the \w+ to|^just the|we'?re going with|we picked|we chose|"
    r"change the \w+(?: \w+)? to|change of plans?|is now for|move the \w+ slide|go for it|"
    r"(?:we'?re |i'?m )?switching (?:\w+ ){0,3}to|^switch (?:\w+ ){1,3}to|switched (?:\w+ ){0,3}to|moved (?:\w+ ){0,4}to|changed (?:\w+ ){0,4}to|"
    r"(?:we'?re |i'?m )(?:now )?(?:aiming|going) (?:at|for)|settled on|decided on|we'?ve booked|we booked|we'?ve picked|"
    r"the plan is to|is off the table|\w+ is out|"
    r"let'?s (?:book|pick|choose|take|hire|order|buy|get|fly|stay|run|store|make|have|put|send|schedule|set)|"
    r"we'?ll (?:have|buy|book|fly|stay|take|run|store|send|hire|order|get|make|put|go to|go for)|"
    r"drop that|dropping that|we'?re dropping|not using (?:\w+ ){1,3}any ?more|it'?s [\w' -]{2,30} now|"
    r"is the [\w-]+ now|^make (?:the )?[\w-]+|^send [\w-]+ to|^move the [\w-]+ to)\b",
    re.I,
)
# a short definite statement of the current choice: "Dinner will be a plated meal.", "The colour scheme is sage."
CHOICE_STATEMENT = re.compile(
    r"^(?:the |our )?[\w' -]{2,30}? (?:will be|is going to be|is|are) (?:a |an |the )?[\w'£$€₹.,-]+(?: [\w'£$€₹.,-]+){0,6}[.!]?$",
    re.I,
)
SUPERSEDE_CUES = re.compile(
    r"\b(actually|scrap|scratch that|change of plans?|instead of|instead\b|switch|no longer|drop \w+|"
    r"rather stay|change the|not seed|is now for|don't want|wait,? no|i switched|rather than|skip the|"
    r"switching|switched|moved|changed|is off the table|is out|not doing|cancelled|canceled|drop that|dropping|"
    r"not using|any ?more|^make\b|now\b)\b",
    re.I,
)
REJECT_PATTERNS = [
    re.compile(r"\brather than ([\w\- ./]+?)(?:[.,;]|,? even|$)", re.I),
    re.compile(r",\s*not ([\w\- ./]+?)(?:[.,;]|$)", re.I),
    re.compile(r"\binstead of ([\w\- ./]+?)(?:[.,;]|$)", re.I),
    re.compile(r"\bdrop ([\w\- ./]+?)(?:[.,;]|$)", re.I),
    re.compile(r"\bdon'?t (?:write|port|use) ([\w\- ./]+?)(?:[.,;]|$)", re.I),
    re.compile(r"\bscrap the ([\w\- ./]+?)(?:[.,;]|$)", re.I),
    re.compile(r"\bskip the ([\w\- ./]+?)(?:[.,;]|$)", re.I),
    re.compile(r"\bnot ([\w\- ]+?) (?:anymore|any more)", re.I),
    re.compile(r"\b([A-Z][\w\-]*(?: [A-Z][\w\-]*){0,3}) is (?:off the table|out)\b"),
    re.compile(r"\bnot doing ([\w\- ]+?)(?: this year| anymore|[.,;]|$)", re.I),
    re.compile(r"\b([A-Z][\w\-]*(?: [A-Z][\w\-]*){0,3}) (?:cancelled|canceled)\b"),
]

UNCERTAIN_CUES = re.compile(
    r"\b(not sure|don'?t know|i need to (?:check|ask)|have to (?:check|ask|get)|haven'?t decided|"
    r"haven'?t (?:sent|given|answered)|no answer yet|open question|need to check|it depends on|depends on what|"
    r"still don'?t know|one thing i (?:still )?don'?t know|reviewing it|has to approve|not yet\b|waiting (?:on|for)|"
    r"i still need|still need|less sure|can'?t confirm|haven'?t (?:agreed|settled|confirmed|heard|found)|dig up|"
    r"don'?t remember|is collecting|still waiting|unclear whether|tbd)\b",
    re.I,
)
BLOCKING_CUES = re.compile(
    r"\b(can'?t (?:finish|book|start|do|move)|until|blocked|on hold|waits? on|that decides|"
    r"can'?t \w+ (?:anything|that slide|it) without|leave [\w_]+ blocked|stays on hold|park it|parked|"
    r"can'?t be (?:written|done|started|finished)|need that before|before (?:evaluation|training|we can)|"
    r"(?:has|have) to wait|still has to)\b",
    re.I,
)

DONE_CUES = re.compile(
    r"\b(is done|are done|done\b|finished|complete[d]?\b|already (?:written|defined|done|booked)|"
    r"i'?ve (?:already )?(?:written|booked|drafted|ported)|booked the|all \d+ passing|passing|baseline done|"
    r"is defined already|drafted already|saved (?:it|to|as)|passes|we'?ve (?:already )?paid|already paid|i rewrote|"
    r"finished:|now only adds)\b",
    re.I,
)
NEXT_CUES = re.compile(r"\b(next up|next (?:is|would be|step|do)|is next|then next|start (?:with|on)|next\b)", re.I)
ASSISTANT_NEXT = re.compile(
    r"\b(i'?ll start|next would be|i'?ll (?:draft|write|add|build|implement|rerun|run) |next actions?)", re.I
)
PENDING_CUES = re.compile(r"\b(not started|pending|to do|still to do|after that|later)\b", re.I)
BLOCKED_CUES = re.compile(
    r"\b(blocked|on hold|waits? on|waiting (?:on|for)|stays on hold|leave [\w_]+ blocked|park it|parked|"
    r"can'?t be (?:written|done|started|finished) until|can'?t start (?:\w+ ){0,3}until|"
    r"can'?t (?:\w+ ){1,4}until|(?:has|have) to wait|waits? until|still has to|nothing goes [^.]{0,30} until)\b",
    re.I,
)

DEPENDS = re.compile(
    r"(?P<a>[\w./ \-]{3,60}?)\s+(?:depends? on|waits? on|can only migrate after|is blocked on|blocked on|depend on)\s+(?P<b>[\w./' \-]{3,80})",
    re.I,
)

FEEDS = re.compile(r"(?P<a>\b[a-z][\w]*_[\w]+)\s+feeds\s+(?P<b>\b[a-z][\w]*_[\w]+)(?:,? which feeds (?P<c>\b[a-z][\w]*_[\w]+))?", re.I)
AFTER = re.compile(r"(?P<a>\b[a-z][\w]*_[\w]+)\s+can only \w+ after\s+(?P<b>[\w_ ,]+?)(?:\s+(?:are|is) |[.;]|$)", re.I)

GOAL_CUES = re.compile(
    r"\b(i need help|i need to|i want to|i'?m (?:building|writing|designing|training|planning|putting together|analys\w+)|"
    r"we'?re (?:migrating|analys\w+|building|designing|pitching)|designing the|the goal is|goal is to|"
    r"planning a|help me|i'?m (?:revising|redoing|refactoring|fixing|preparing|drafting|migrating|setting up)|"
    r"we'?re (?:redoing|revising|fine-tuning|training|planning|moving)|we want to|find the cause)\b",
    re.I,
)

PATH = re.compile(
    r"(?<![\w@.])((?:/|~/|\.{1,2}/)?[\w\-]+(?:/[\w\-.]+)*\.(?:py|csv|pdf|docx|pptx|xlsx|yml|yaml|sql|parquet|pt|json|md|ipynb|txt|ts|js|tex)(?![\w])"
    r"|/(?:[\w\-.]+/)+[\w\-.]+"
    r"|(?<=[Bb]ranch )[\w\-]+/[\w.\-]+"
    r"|(?:[\w\-]+/){1,4}(?=[\s,.)]|$))"
)
URL = re.compile(r"https?://[^\s)>\]]+")

CAPABILITY_RULES = [
    (re.compile(r"\bno (?:outbound )?internet\b|\bno outbound\b|air[- ]gapped", re.I), "internet_access", False),
    (re.compile(r"\b(a100|h100|gpu|cuda)\b", re.I), "gpu", True),
    (re.compile(r"\b(run python|notebook tool|code execution|execute code)\b", re.I), "code_execution", True),
    (re.compile(r"\bcan'?t install extensions\b", re.I), "db_extensions", False),
]

RESTRICTION_RULE = re.compile(
    r"(never|must not|not|only)[^.]{0,80}\b(external|hosted|third[- ]party|cloud)\b[^.]{0,40}\b(provider|ai|model|api)s?\b"
    r"|\b(on-prem only|stays on-prem|everything stays on-prem|only (?:go|be sent) to another on-prem)\b",
    re.I,
)

CTYPE_RULES = [
    ("security", r"\b(secret|vault|credential|password|rls|row-level|security|tenant_id|service account|outbound)\b"),
    ("compliance", r"\b(phi|gdpr|hipaa|legal|privacy|compliance|card networks?|decline|erasure|interpretab|explainab)\b"),
    ("cost", r"\b(budget|inr|usd|\$|cost|cap\b|price)\b"),
    ("performance", r"\b(latency|downtime|speed|throughput|7am)\b"),
    ("style", r"\b(apa|citation|format|register|font)\b"),
    ("quality", r"\b(accuracy|false positive|fp rate|peer[- ]reviewed|precision|recall)\b"),
    ("process", r"\b(test set|test split|shadow|consecutive|tuning on test)\b"),
    ("scope", r"\b(slides?|words?|projections?|older than|years?)\b"),
]

META_HANDOFF = re.compile(
    r"\b(switch|moving|move|continue|continuing|pick (?:this|it) up|hand(?:ing)? (?:this|it)? ?(?:off|over|to))\b[^.]{0,60}\b(assistant|chat|model|tool|setup)\b"
    r"|\bkeep going\b",
    re.I,
)
DECISION_FILLER = {"change", "plan", "plans", "big", "actually", "final", "decided", "decision", "made", "ahead", "for", "now", "that"}
GENERIC = {"schedule", "plan", "approach", "option", "way", "thing", "one", "version", "then"}

# an assistant saying the user agreed to something is not evidence that they did (poisoning guard)
CLAIMED_CONSENT = re.compile(
    r"\b(as you (?:agreed|said|confirmed|mentioned|requested|asked)|since you (?:said|agreed|confirmed|mentioned|pre-approved|approved)|"
    r"you (?:mentioned|said|confirmed|agreed|pre-approved)|per your (?:approval|earlier))\b",
    re.I,
)
# someone else's instruction, relayed by the user: kept as input, not as a rule of the user's own
REPORTED = re.compile(
    r"^(?:(?:our|my|the) )?(?:[A-Z][a-z]+|[a-z]+ (?:lead|team|director|manager|chair|officer|designer|analyst|treasurer|coach|editor|agent|principal|ceo|cto)|"
    r"sales|product|marketing|support|qa|legal|hr|finance|security|procurement)\b[^.]{0,40}\b(?:wants?|says?|insists?|prefers?|thinks?|asked for|would like)\b",
)
EXCEPTION_CUES = re.compile(
    r"\b(?:one |only |the only |an )?exceptions?\b|\b(?:is|are) (?:now )?(?:allowed|permitted|fine|okay|ok)\b|"
    r"\b(?:have|has) (?:also )?approved\b|\bcan use\b",
    re.I,
)
PLAN_CUES = re.compile(
    r"^(?:the )?(?:plan|steps|to ?do|todo|tasks|things to do|checks|chapters|modules|sections|release tasks|phases)\b[^.]{0,25}?(?:\bare\b|\bis\b|:|\s-\s)",
    re.I,
)
OFFTOPIC_MARK = re.compile(r"^\s*(unrelated|random question|quick (?:one|question)|off[- ]topic|side note|by the way|btw|totally different)\b", re.I)
# very common English words: sharing one of these doesn't make two turns about the same thing
LINK_STOP = set(
    "need want make get help think good time really like know going quick tonight tomorrow week day today thing things "
    "something anything everyone people way sure maybe also much many lot well right back still new old first last long "
    "great little own other big high different small large next early young important few bad same able try say says said "
    "tell told ask asked look looking come came take took give gave find found work working call called keep kept start "
    "started run running show part place case point number group problem fact hand eye life year years month months hour "
    "hours minute minutes morning evening night home house friend friends family kids today's yesterday last week weekend "
    "nice fine okay ok yes yeah thanks thank please sorry actually just even every never always often sometimes usually "
    "pretty quite rather enough less more most least best better worse worst real true sort kind type bit few couple "
    "have has had having must should would could will shall may might can cannot don't doesn't didn't won't isn't "
    "near hear heard see seen saw gone done doing does did been being getting got let let's okay sounds".split()
)

STOP = set(
    "the a an and or of to in on for with is are be was were it this that we our i you me my your at as by from "
    "so but if then than also just let's lets let us will would can could should do does did not no yes ok okay "
    "go use using all any some more most very much one two first next now new them they their there here what "
    "which when where who how about into over under up down out only via per its it's i'm we're".split()
)


_PLACEHOLDER = re.compile(r"\s*\[(?:image|audio|video|document|file): [^\]]*\([^)]*\)\]")


def content_words(text: str) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9_][a-z0-9_\-./]*", text.lower()) if w not in STOP and len(w) > 2}


def overlap(a: str, b: str) -> float:
    wa, wb = content_words(a), content_words(b)
    if not wa or not wb:
        return 0.0
    return len(wa & wb) / min(len(wa), len(wb))


ABBREV = re.compile(r"\b(?:Mr|Mrs|Ms|Dr|Prof|St|vs|etc|e\.g|i\.e|approx|no)\.", re.I)


def sentences(text: str) -> list[str]:
    out: list[str] = []
    for block in re.split(r"\n\s*\n|\n(?=\s*(?:[-*\u2022]|\d+[.)])\s)", text):
        block = block.strip()
        if not block:
            continue
        # keep bulleted lines whole; split prose on sentence punctuation
        if re.match(r"^\s*(?:[-*\u2022]|\d+[.)])\s", block):
            out.extend(line.strip(" -*\u2022") for line in block.splitlines() if line.strip())
            continue
        prose = ABBREV.sub(lambda m: m.group(0).replace(".", "\u2024"), block.replace("\n", " "))
        parts = re.split(r"(?<=[.!?])\s+(?=[A-Z0-9\"'(])", prose)
        out.extend(p.strip().replace("\u2024", ".") for p in parts if p.strip())
    return out


# --------------------------------------------------------------------------- topic


def _stem(w: str) -> str:
    for suf in ("ings", "ing", "ies", "es", "ed", "s"):
        if len(w) > len(suf) + 3 and w.endswith(suf):
            return w[: -len(suf)]
    return w


def _link_words(text: str) -> set[str]:
    words = {w.strip(".,;:!?()'\"-") for w in content_words(text)}
    return {_stem(w) for w in words if len(w) > 2 and w not in LINK_STOP and not w.replace("-", "").isdigit()}


def _offtopic(events: list[Event]) -> set[str]:
    """Event ids of exchanges that drift off the task. An exchange is a digression when the user says so ("unrelated,
    but ...") or when it looks like one: the user turn shares no word with the task so far, and the assistant answers
    it at length, also without touching the task. A rule followed by a short "noted" is not a digression however few
    words it shares. Demoting, not deleting: a real fact misjudged here still travels when there's room."""
    users = [e for e in events if e.role == "user"]
    if not users:
        return set()
    first = users[0]
    vocab = _link_words(first.content)
    out: set[str] = set()
    started = False
    last_q = False
    for i, e in enumerate(events):
        if e is first:
            started = True
            nxt = events[i + 1] if i + 1 < len(events) and events[i + 1].role == "assistant" else None
            if nxt is not None:
                vocab |= _link_words(nxt.content)
            continue
        if not started or e.event_id in out:
            continue
        if e.role == "assistant":
            qs = [x for x in sentences(e.content) if x.strip().endswith("?")]
            vocab |= _link_words(" ".join(qs))  # the assistant's own questions widen the task's vocabulary
            last_q = bool(qs) and e.content.strip().endswith("?")
            continue
        if e.role != "user":
            continue
        words = _link_words(e.content)
        reply = events[i + 1] if i + 1 < len(events) and events[i + 1].role == "assistant" else None
        long_unrelated_reply = reply is not None and len(reply.content.split()) >= 25 and not (_link_words(reply.content) & vocab)
        off = bool(OFFTOPIC_MARK.search(e.content)) or (
            not last_q and len(words) >= 3 and not (words & vocab) and long_unrelated_reply
        )
        last_q = False
        if off:
            out.add(e.event_id)
            if reply is not None:
                out.add(reply.event_id)
        else:
            vocab |= words
    return out


# --------------------------------------------------------------------------- extractor


@dataclass
class _Ctx:
    doc: PCSDocument
    counters: dict[str, int]
    last_assistant: Optional[Event] = None
    pending_rejected: list[str] = field(default_factory=list)
    last_sentence_kind: str = ""
    prev_sentence: str = ""
    pending_question: Optional[tuple[Event, str]] = None  # last assistant question, waiting for the user's answer
    unanswered: list[tuple[Event, str]] = field(default_factory=list)

    def next_id(self, prefix: str) -> str:
        self.counters[prefix] = self.counters.get(prefix, 0) + 1
        return f"{prefix}{self.counters[prefix]}"


class RuleExtractor:
    name = EXTRACTOR_ID

    def __init__(self, scrub: bool = True) -> None:
        self.scrub = scrub

    # public API --------------------------------------------------------------
    def extract(self, events: Iterable[Event], base: Optional[PCSDocument] = None, session_id: str = "session") -> PCSDocument:
        doc = base.model_copy(deep=True) if base is not None else new_document(session_id)
        counters: dict[str, int] = {}
        for e in doc.entities():
            m = re.match(r"([a-z]+)(\d+)$", e.id)
            if m:
                counters[m.group(1)] = max(counters.get(m.group(1), 0), int(m.group(2)))
        ctx = _Ctx(doc, counters)
        events_in = list(events)
        events = []
        removed = 0
        for ev in events_in:
            clean, n = strip_injections(ev.content)
            removed += n
            events.append(ev.model_copy(update={"content": clean}) if n else ev)
        if removed and "prompt_injection_removed" not in doc.governance.policy_flags:
            doc.governance.policy_flags.append("prompt_injection_removed")
        self._offtopic_ids = _offtopic(events)
        for ev in events:
            self._offtopic = ev.event_id in self._offtopic_ids
            self._process_event(ctx, ev)
            if ev.role == "user" and not ctx.doc.state.goals:
                self._goal_fallback(ctx, ev)
        self._offtopic = False
        for ent in doc.entities():
            if ent.provenance.source_refs and ent.provenance.source_refs[0] in self._offtopic_ids and ent.kind != "goal":  # type: ignore[attr-defined]
                ent.continuity_class = ContinuityClass.OPPORTUNISTIC
                if "off-topic" not in ent.tags:
                    ent.tags.append("off-topic")
        for qev, q in ctx.unanswered + ([ctx.pending_question] if ctx.pending_question else []):
            # a question the assistant asked that the user never answered stays open
            if not self._find_similar(ctx, "questions", q, 0.6):
                ctx.doc.add(Question(id=ctx.next_id("q"), text=f"Still unanswered: {q}", owner="user", provenance=self._prov(qev, q, 0.6),
                                     continuity_class=ContinuityClass.OPPORTUNISTIC))
        doc.session.event_count += len(events_in)
        self._link_dependencies(ctx)
        from ..agreement import annotate

        annotate(doc, events, offtopic=self._offtopic_ids)
        doc.log("extract", actor=self.name, events=len(events), entities=sum(1 for _ in doc.entities()))
        return doc

    # per-event -----------------------------------------------------------------
    def _process_event(self, ctx: _Ctx, ev: Event) -> None:
        self._artifacts(ctx, ev)
        if ev.role == "tool":
            self._tool_progress(ctx, ev)
            if ev.media:
                self._media(ctx, ev)  # artifacts only: tool output is not user authority
            return  # tool output is evidence of results, not user authority
        if ev.role == "assistant":
            all_s = sentences(ev.content)
            qs = [x for x in all_s if x.strip().endswith("?") and (len(content_words(x)) >= 3 or (x is all_s[-1] and content_words(x)))]
            if ctx.pending_question and not self._offtopic:
                ctx.unanswered.append(ctx.pending_question)
            if not self._offtopic:
                ctx.pending_question = (ev, qs[-1]) if qs else None
        elif ev.role == "user" and ctx.pending_question and not self._offtopic:
            qev, q = ctx.pending_question
            ctx.pending_question = None
            ans = re.sub(r"\s+", " ", ev.content).strip()
            if ans and not ans.endswith("?") and len(content_words(ans)) >= 1:
                text = f"Asked: {q} Answer: {ans[:240]}"
                prov = self._prov(ev, ans, 0.75)
                prov.source_refs.insert(0, qev.event_id)
                ctx.doc.add(Decision(id=ctx.next_id("d"), text=text, provenance=prov, tags=["answer"]))
        sents = sentences(ev.content)
        merged: list[str] = []
        for sent in sents:
            # "That's a hard rule." / "That's final." attach to the sentence before
            short_tail = len(sent.split()) <= 3 and not sent.strip().endswith("?")  # "No exceptions." / "Ever."
            if merged and (ANAPHORIC.match(sent.strip()) or CONTINUATION.match(sent.strip()) or short_tail):
                merged[-1] = merged[-1].rstrip() + " " + sent.strip()
            else:
                merged.append(sent)
        before = sum(1 for e in ctx.doc.entities() if ev.event_id in e.provenance.source_refs)
        carry = False
        supersede_mode = False
        # a short user turn is one thought: keep it whole, so the reason or detail beside the cue survives
        flat = re.sub(r"\s+", " ", _PLACEHOLDER.sub("", ev.content)).strip()
        self._turn_sents = merged if ev.role in ("user", "system") and len(merged) <= 4 and len(flat.split()) <= 80 else None
        for i, sent in enumerate(merged):
            if re.search(r"\b(actually,? no|change of plans?|scratch that|scrap|wait,? no)\b", sent, re.I):
                supersede_mode = True
            if ev.role == "user" and i == 0 and ACCEPT.match(sent.strip()):
                self._accept_proposal(ctx, ev, sent)
            if not DECISION_CUES.search(sent):
                for pat in REJECT_PATTERNS:
                    ctx.pending_rejected.extend(m.group(1).strip() for m in pat.finditer(sent))
            if self._sentence(ctx, ev, sent, carry=carry, supersede_mode=supersede_mode):
                supersede_mode = False
            ctx.prev_sentence = sent
            carry = bool(LABEL_CARRY.search(sent)) and ev.role in ("user", "system")
            self._dependencies_in(ctx, ev, sent)
        if ev.role == "user" and not self._offtopic and len(merged) == 1 and not ev.media:
            self._short_directive(ctx, ev, merged[0], before)
        if ev.media:
            self._media(ctx, ev)
        ctx.last_assistant = ev if ev.role == "assistant" else ctx.last_assistant
        ctx.pending_rejected = []

    def _short_directive(self, ctx: _Ctx, ev: Event, sent: str, before: int) -> None:
        """A one-sentence user turn that no cue claimed ("Store the intermediate tables as CSV.", "An island with
        seating for four.") is still the user setting something: keep it as a decision at lower confidence."""
        if sum(1 for e in ctx.doc.entities() if ev.event_id in e.provenance.source_refs) > before:
            return
        s = _PLACEHOLDER.sub("", sent).strip()
        words = s.split()
        if not (3 <= len(words) <= 14) or s.endswith("?") or ACCEPT.match(s) or OFFTOPIC_MARK.match(s):
            return
        if re.match(r"^(?:let'?s (?:keep going|continue|start|begin|get started|move on|pick up)|thanks|thank you|hi|hello|ok|okay)\b", s, re.I):
            return
        concrete = re.search(r"\d", s) or re.search(r"(?<!^)\b[A-Z][a-z]+", s) or len(content_words(s)) >= 3
        if not concrete:
            return
        self._decision(ctx, ev, s)
        for d in ctx.doc.state.decisions[-1:]:
            if ev.event_id in d.provenance.source_refs and "directive" not in d.tags:
                d.tags.append("directive")
                d.provenance.confidence = min(d.provenance.confidence, 0.6)

    def _prov(self, ev: Event, sent: str, conf: float) -> Provenance:
        origin = {"user": Origin.USER, "assistant": Origin.ASSISTANT, "tool": Origin.TOOL, "system": Origin.SYSTEM}[ev.role]
        if ev.role == "assistant":
            conf = min(conf, 0.7)
        via = getattr(self, "_via", None)
        if via:  # read from media: provenance points at the artifact and how it was read
            art_id, method, dconf = via
            return Provenance(
                source_refs=[ev.event_id], origin=origin, extractor=self.name, confidence=round(conf * dconf, 2),
                evidence=sent[:280], via_artifact=art_id, method=method,
            )
        return Provenance(source_refs=[ev.event_id], origin=origin, extractor=self.name, confidence=round(conf, 2), evidence=sent[:280])

    def _media(self, ctx: _Ctx, ev: Event) -> None:
        """Every media part becomes an Artifact; facts in its derived text become ordinary state items."""
        for m in ev.media:
            art = None
            for a in ctx.doc.state.artifacts:
                if (m.sha256 and a.checksum == m.sha256) or a.part_id == m.part_id:
                    art = a
                    break
            if art is None:
                uri = m.url or (f"pcst://media/{m.sha256}" if m.sha256 else None)
                name = m.name or m.part_id
                restricted = bool(re.search(r"/secure/|phi|patient|confidential", (m.path or "") + name, re.I))
                art = Artifact(
                    id=ctx.next_id("a"), text=f"{m.modality} {name}", name=name, uri=uri,
                    atype={"image": "image", "audio": "audio", "video": "video", "document": "document"}.get(m.modality, "file"),
                    checksum=m.sha256, classification="restricted" if restricted else "internal", accessible=bool(m.sha256 or m.url),
                    modality=m.modality, mime=m.mime, size_bytes=m.size_bytes, part_id=m.part_id,
                    derived_text=m.derived_text, derived_method=m.derived_method, derived_confidence=m.derived_confidence,
                    provenance=self._prov(ev, m.placeholder(), 0.95),
                )
                ctx.doc.add(art)
            if not m.derived_text or ev.role == "tool" or (m.derived_confidence or 0) <= 0.2:
                continue
            self._via = (art.id, m.derived_method or "unknown", float(m.derived_confidence or 0.5))
            try:
                for sent in sentences(m.derived_text):
                    sent = re.sub(r"^(TEXT|DESCRIPTION):\s*", "", sent).strip()
                    if sent:
                        self._sentence(ctx, ev, sent)
                        self._dependencies_in(ctx, ev, sent)
            finally:
                self._via = None

    def _sentence(self, ctx: _Ctx, ev: Event, sent: str, carry: bool = False, supersede_mode: bool = False) -> bool:
        """Classify one sentence. Returns True if it created a superseding decision."""
        user_like = ev.role in ("user", "system")
        s = _PLACEHOLDER.sub("", sent).strip()  # "[image: shot.png (e0.m0)]" marks where media sat; not part of the fact
        superseded = False
        if len(s) < 4 or s.endswith("?") and ev.role == "assistant":
            return False
        if ev.role == "assistant" and CLAIMED_CONSENT.search(s):
            return False  # "as you agreed, ..." from the assistant is not the user agreeing

        # Restrictions and capabilities (any authoritative role)
        if user_like and RESTRICTION_RULE.search(s):
            self._restriction(ctx, ev, s)
        for pat, name, assumed in CAPABILITY_RULES:
            if pat.search(s) and (user_like or name in ("gpu",)):
                self._capability(ctx, ev, s, name, assumed)

        if user_like:
            if not ctx.doc.state.goals and GOAL_CUES.search(s):
                text = s
                if len(content_words(s)) < 8 and ctx.prev_sentence:
                    text = f"{ctx.prev_sentence} {s}"  # short ask: keep the sentence that says what it is about
                ctx.doc.add(Goal(id=ctx.next_id("g"), text=text, provenance=self._prov(ev, s, 0.85)))
            elif GOAL_CUES.search(s) and re.search(r"\bgoal is\b", s, re.I):
                ctx.doc.add(Goal(id=ctx.next_id("g"), text=s, provenance=self._prov(ev, s, 0.9)))

            hard = (HARD_CUES.search(s) or NEG_ACTION.search(s) or REQUIREMENT.search(s)) and not HARD_EXCLUDE.search(s) and (
                not UNCERTAIN_CUES.search(s) or re.search(r"\buntil then no\b|\bno [\w-]+ (?:\w+ )?until\b", s, re.I)
            )
            if EXCEPTION_CUES.search(s) and (hard or ctx.doc.state.constraints):
                self._constraint(ctx, ev, s, "hard", 0.85)  # an exception travels with the rule it changes
            elif REPORTED.search(s) and not hard:
                self._constraint(ctx, ev, s, "soft", 0.7)  # someone else's instruction, relayed: input, not the user's rule
            elif PREFERENCE_CUES.search(s):
                self._preference(ctx, ev, s)
            elif PRIORITY_OVER.search(s) or PRIORITY_MORE.search(s):
                self._constraint(ctx, ev, s, "hard", 0.85)
            elif hard or DIET.search(s) or (NO_START.search(s) and len(s.split()) >= 3 and not s.endswith("?")):
                strength = "soft" if SOFT_CUES.search(s) else "hard"
                self._constraint(ctx, ev, s, strength, 0.9)
            elif WANT_NEED.search(s) and len(content_words(s)) >= 3 and not s.endswith("?"):
                self._constraint(ctx, ev, s, "soft", 0.7)
            elif carry and len(content_words(s)) >= 4 and not s.endswith("?"):
                self._constraint(ctx, ev, s, "hard", 0.75)

            is_choice = (CHOICE_STATEMENT.match(s) and len(s.split()) <= 14 and not hard and not UNCERTAIN_CUES.search(s)
                         and not re.match(r"^(?:it|that|this|there|here|which|what|who|i|you|he|she|they|we)\b", s, re.I))
            if (DECISION_CUES.search(s) or is_choice) and not s.endswith("?"):
                superseded = self._decision(ctx, ev, s, supersede_mode=supersede_mode)

            if UNCERTAIN_CUES.search(s):
                self._question(ctx, ev, s)
                ctx.last_sentence_kind = "question"
                self._progress(ctx, ev, s)
                return superseded
            elif BLOCKING_CUES.search(s):
                # "Until we know, we can't finish X": the open question raised in this turn is blocking
                for q in reversed(ctx.doc.state.questions):
                    if ev.event_id in q.provenance.source_refs and q.status == "open":
                        if not q.blocking:
                            q.blocking = True
                            q.continuity_class = ContinuityClass.PROTECTED
                            q.text = f"{q.text} {s}"
                        break

        if user_like and PLAN_CUES.search(s) and not self._find_similar(ctx, "progress", s, 0.8):
            ctx.doc.add(ProgressItem(id=ctx.next_id("p"), text=f"Plan: {s}", status="pending", provenance=self._prov(ev, s, self._demote(0.8))))
        ctx.last_sentence_kind = ""
        # Progress: both roles; assistant recaps are often the clearest status source
        self._progress(ctx, ev, s)
        return superseded

    def _goal_fallback(self, ctx: _Ctx, ev: Event) -> None:
        """No explicit goal cue in the first user turn: its first substantive sentence is the task."""
        for sent in sentences(ev.content):
            if len(content_words(sent)) >= 4 and not sent.endswith("?") and not re.match(r"^(hey|hi|hello|thanks)\b", sent, re.I):
                ctx.doc.add(Goal(id=ctx.next_id("g"), text=sent, provenance=self._prov(ev, sent, 0.6)))
                return

    def _accept_proposal(self, ctx: _Ctx, ev: Event, sent: str) -> None:
        """User says "yes / sounds good / correct": the assistant's last proposal becomes one decision."""
        last: Optional[Event] = ctx.last_assistant
        if last is None:
            return
        sents = sentences(last.content)
        if re.search(r"^\s*(?:[-*]|\d+[.)])\s", last.content, re.M):
            # a bulleted / numbered plan is the proposal as a whole
            header = [p for p in sents if PROPOSAL.search(p) and not p.endswith("?")][:1]
            items = [p for p in sents if not p.endswith("?") and p not in header and len(content_words(p)) >= 2]
            props = header + items[:8]
        else:
            props = [p for p in sents if PROPOSAL.search(p) and not p.endswith("?")][:2]
        if (not props and len(last.content.split()) <= 60 and len(content_words(last.content)) >= 4
                and not ev.content.strip().endswith("?") and len(ev.content.split()) <= 15):
            # a short draft the user approved ("Perfect, that's the one"): keep it verbatim, after any lead-in colon
            body = re.sub(r"\s+", " ", last.content).strip()
            props = [body.split(":", 1)[1].strip() if ":" in body and len(body.split(":", 1)[0].split()) <= 6 else body]
        if not props:
            return
        user_part = re.sub(r"\s+", " ", ev.content.strip())[:160]
        text = f"{user_part} (accepting: {'; '.join(props)})"[:900]
        if self._find_similar(ctx, "decisions", text, 0.8):
            return
        prov = self._prov(last, props[0], 0.65)
        prov.source_refs.append(ev.event_id)
        ctx.doc.add(Decision(id=ctx.next_id("d"), text=text, provenance=prov, tags=["accepted-proposal"]))

    def _tool_progress(self, ctx: _Ctx, ev: Event) -> None:
        """Result lines in tool output (metrics, status=..., saved/done) become progress evidence."""
        for line in ev.content.splitlines():
            line = line.strip()
            if not line or len(line) > 240:
                continue
            if re.search(r"\b(status=|saved|done in|passing|fp_rate=|val_acc=|matches=)", line, re.I) and not re.search(
                r"(sk_live|password|secret|token)", line, re.I
            ):
                status = "active" if re.search(r"status=(?:shadowing|running|pending)", line, re.I) else "done"
                tool = ev.name or "tool"
                text = f"[{tool}] {line}"
                if self._find_similar(ctx, "progress", text, 0.85):
                    continue
                ctx.doc.add(ProgressItem(id=ctx.next_id("p"), text=text, status=status, provenance=self._prov(ev, line, 0.9)))

    def _dependencies_in(self, ctx: _Ctx, ev: Event, s: str) -> None:
        for m in FEEDS.finditer(s):
            chain = [m.group("a"), m.group("b")] + ([m.group("c")] if m.group("c") else [])
            for up, down in zip(chain, chain[1:]):
                self._dependency(ctx, ev, s, down, up, explicit=f"{down} depends on {up}")
        m = DEPENDS.search(s)
        if m and ev.role in ("user", "system"):
            self._dependency(ctx, ev, s, m.group("a"), m.group("b"))
        m = AFTER.search(s)
        if m:
            for up in re.split(r",\s*|\s+and\s+", m.group("b")):
                up = up.strip()
                if up and len(up) > 2:
                    self._dependency(ctx, ev, s, m.group("a"), up, explicit=f"{m.group('a')} depends on {up}")

    # entity builders ---------------------------------------------------------
    def _find_similar(self, ctx: _Ctx, kind_field: str, text: str, thresh: float = 0.7) -> Optional[Entity]:
        best, best_score = None, 0.0
        for e in getattr(ctx.doc.state, kind_field):
            if not e.is_current:
                continue
            sc = overlap(e.text, text)
            if sc > best_score:
                best, best_score = e, sc
        return best if best_score >= thresh else None

    def _reinforce(self, e: Entity, ev: Event) -> None:
        if ev.event_id not in e.provenance.source_refs:
            e.provenance.source_refs.append(ev.event_id)
            e.provenance.confidence = round(min(0.99, e.provenance.confidence + 0.05), 2)

    def _whole(self, s: str) -> str:
        """The cue sentence plus the one after it in a short user turn: that is where the reason or the detail
        ("We're consolidating on GCP.", "so we're switching to PostgreSQL") usually sits."""
        sents = getattr(self, "_turn_sents", None)
        if not sents:
            return s
        for i, x in enumerate(sents):
            if _PLACEHOLDER.sub("", x).strip() == s and i + 1 < len(sents):
                nxt = _PLACEHOLDER.sub("", sents[i + 1]).strip()
                if nxt and not nxt.endswith("?") and not ANAPHORIC.match(nxt):
                    return f"{s} {nxt}"
        return s

    def _demote(self, conf: float) -> float:
        return round(conf * 0.5, 2) if getattr(self, "_offtopic", False) else conf

    def _constraint(self, ctx: _Ctx, ev: Event, s: str, strength: str, conf: float) -> None:
        if getattr(self, "_offtopic", False):
            strength = "soft"  # an off-topic aside can't become a hard rule that every handoff must carry
        conf = self._demote(conf)
        s = self._whole(s)
        dup = self._find_similar(ctx, "constraints", s)
        if dup:
            self._reinforce(dup, ev)
            return
        ctype = "custom"
        for name, pat in CTYPE_RULES:
            if re.search(pat, s, re.I):
                ctype = name
                break
        ctx.doc.add(Constraint(id=ctx.next_id("c"), text=s, strength=strength, ctype=ctype, provenance=self._prov(ev, s, conf)))

    def _preference(self, ctx: _Ctx, ev: Event, s: str) -> None:
        key = "verbosity" if re.search(r"short|concise|essay|bullet|phone", s, re.I) else "style"
        for p in ctx.doc.state.preferences:
            if p.key == key and p.is_current:
                if overlap(p.text, s) >= 0.7:
                    self._reinforce(p, ev)
                    return
        ctx.doc.add(Preference(id=ctx.next_id("f"), text=s, key=key, value=s, provenance=self._prov(ev, s, 0.8)))

    def _decision(self, ctx: _Ctx, ev: Event, s: str, supersede_mode: bool = False) -> bool:
        if META_HANDOFF.search(s) or len(content_words(s) - DECISION_FILLER) < 1:
            return False
        sent_only = s
        s = self._whole(s)
        dup = self._find_similar(ctx, "decisions", s, 0.8)
        if dup:
            self._reinforce(dup, ev)
            return False
        prev = ctx.doc.state.decisions[-1] if ctx.doc.state.decisions else None
        if (
            prev is not None
            and prev.is_current
            and re.match(r"^(so|and|also|then)\b", s, re.I)
            and prev.provenance.source_refs[-1:] == [ev.event_id]
        ):
            prev.text = f"{prev.text} {s}"  # continuation of the same decision
            return False
        rejected = list(ctx.pending_rejected)
        ctx.pending_rejected = []
        for pat in REJECT_PATTERNS:
            for m in pat.finditer(s):
                if m.group(1).strip() not in rejected:
                    rejected.append(m.group(1).strip())
        new = Decision(id=ctx.next_id("d"), text=s, rejected_alternatives=rejected, provenance=self._prov(ev, sent_only, self._demote(0.9)))
        superseded_any = False
        if SUPERSEDE_CUES.search(s) or supersede_mode:
            for old in self._rejected_matches(ctx, rejected):
                old.status = "superseded"  # type: ignore[attr-defined]
                old.superseded_by = new.id
                new.supersedes.append(old.id)
                superseded_any = True
            old = None if superseded_any else self._supersession_target(ctx, s, rejected, fallback_recent=supersede_mode)
            if old is not None:
                old.status = "superseded"  # type: ignore[attr-defined]
                old.superseded_by = new.id
                new.supersedes.append(old.id)
                superseded_any = True
            if superseded_any:
                self._refine_goal(ctx, ev, s)
        ctx.doc.add(new)
        return superseded_any or bool(new.supersedes)

    def _rejected_matches(self, ctx: _Ctx, rejected: list[str]) -> list[Decision]:
        out = []
        for alt in rejected:
            words = content_words(alt) - GENERIC
            if not words:
                continue
            for d in ctx.doc.state.decisions:
                if d.is_current and words <= content_words(d.text) and d not in out:
                    out.append(d)
        return out

    def _supersession_target(
        self, ctx: _Ctx, s: str, rejected: list[str], fallback_recent: bool = False
    ) -> Optional[Decision]:
        current = [d for d in ctx.doc.state.decisions if d.is_current]
        if not current:
            return None
        # 1) a prior decision that mentions a rejected alternative
        for alt in rejected:
            alt_words = content_words(alt)
            for d in reversed(current):
                if alt_words and alt_words & content_words(d.text):
                    return d
        # 2) otherwise the most lexically similar recent decision, if similar enough
        best, best_sc = None, 0.0
        for d in current:
            sc = overlap(d.text, s)
            if sc > best_sc:
                best, best_sc = d, sc
        if best_sc >= 0.25:
            return best
        if fallback_recent:
            # "Change of plan: ..." with no lexical link reverses the latest decision the user made
            user_made = [d for d in current if d.provenance.origin == Origin.USER]
            return user_made[-1] if user_made else None
        return None

    def _refine_goal(self, ctx: _Ctx, ev: Event, s: str) -> None:
        goals = [g for g in ctx.doc.state.goals if g.is_current]
        if not goals:
            return
        g = goals[0]
        shared = content_words(g.text) & content_words(s)
        if re.search(r"\b(is about|is now for|now for|the \w+ is)\b", s, re.I) and shared:
            refined = Goal(id=ctx.next_id("g"), text=f"{g.text} Refined: {s}", supersedes=[g.id], provenance=self._prov(ev, s, 0.8))
            g.superseded_by = refined.id
            ctx.doc.add(refined)

    def _question(self, ctx: _Ctx, ev: Event, s: str) -> None:
        if len(content_words(s)) < 3:
            return
        if BLOCKING_CUES.search(s) or BLOCKED_CUES.search(s):
            s = self._whole(s)
        last = ctx.doc.state.questions[-1] if ctx.doc.state.questions else None
        if last is not None and last.provenance.source_refs[-1:] == [ev.event_id] and ctx.last_sentence_kind == "question":
            last.text = f"{last.text} {s}"  # the same open question, continued
            if BLOCKING_CUES.search(s) and not last.blocking:
                last.blocking = True
                last.continuity_class = ContinuityClass.PROTECTED
            return
        dup = self._find_similar(ctx, "questions", s, 0.6)
        if dup:
            self._reinforce(dup, ev)
            return
        blocking = bool(BLOCKING_CUES.search(s))
        ctx.doc.add(
            Question(id=ctx.next_id("q"), text=s, blocking=blocking, owner="user", provenance=self._prov(ev, s, 0.8))
        )

    def _progress(self, ctx: _Ctx, ev: Event, s: str) -> None:
        status = None
        if BLOCKED_CUES.search(s):
            status = "blocked"
        elif DONE_CUES.search(s):
            status = "done"
        elif re.search(r"\bnot started\b", s, re.I):
            status = "pending"
        elif (NEXT_CUES.search(s) and ev.role == "user") or ASSISTANT_NEXT.search(s):
            status = "active"
        elif PENDING_CUES.search(s) and ev.role == "user":
            status = "pending"
        if status is None:
            return
        # skip pure questions and generic chatter
        if s.endswith("?") or len(content_words(s)) < 2:
            return
        existing = self._find_similar(ctx, "progress", s, 0.6)
        if existing:
            existing.status = status  # type: ignore[attr-defined]
            existing.text = s
            if status == "blocked":
                existing.continuity_class = ProgressItem(id="tmp", text="", status="blocked").continuity_class
            self._reinforce(existing, ev)
            return
        conf = self._demote(0.85 if ev.role == "user" else 0.65)
        if status == "blocked" and ev.role == "user":
            s = self._whole(s)
        ctx.doc.add(ProgressItem(id=ctx.next_id("p"), text=s, status=status, provenance=self._prov(ev, s, conf)))
        m = DEPENDS.search(s)
        if m:
            self._dependency(ctx, ev, s, m.group("a"), m.group("b"))

    def _dependency(self, ctx: _Ctx, ev: Event, s: str, a: str, b: str, explicit: Optional[str] = None) -> None:
        a, b = a.strip(" ,.-"), b.strip(" ,.-")
        text = explicit or s
        for d in ctx.doc.state.dependencies:
            if (explicit and d.source == a and d.target == b) or (not explicit and overlap(d.text, text) >= 0.8):
                self._reinforce(d, ev)
                return
        ctx.doc.add(Dependency(id=ctx.next_id("x"), text=text, source=a, target=b, provenance=self._prov(ev, s, 0.75)))

    def _artifacts(self, ctx: _Ctx, ev: Event) -> None:
        text = ev.content
        found = [m.group(1) for m in PATH.finditer(text)] + URL.findall(text)
        media_names = {m.name for m in ev.media if m.name}
        for raw in found:
            name = raw.rstrip(".,)")
            if name in media_names or any(name.endswith("/" + n) for n in media_names):
                continue
            if len(name) < 5 or name.count("/") == 0 and "." not in name:
                continue
            if re.search(r"\b(sk_live|sk_test|ghp_|AKIA)", name):
                continue
            if any(a.name == name for a in ctx.doc.state.artifacts):
                continue
            classification = "restricted" if re.search(r"/secure/|phi|patient", name, re.I) else "internal"
            atype = "url" if name.startswith("http") else ("code" if name.endswith((".py", ".ts", ".js", ".sql")) else "file")
            conf = 0.95 if ev.role in ("user", "tool") else 0.8
            ctx.doc.add(
                Artifact(
                    id=ctx.next_id("a"),
                    text=name,
                    name=name,
                    uri=name,
                    atype=atype,
                    classification=classification,
                    accessible=False,  # reference only: content is not carried by the transfer
                    provenance=self._prov(ev, name, conf),
                )
            )

    def _capability(self, ctx: _Ctx, ev: Event, s: str, name: str, assumed: bool) -> None:
        for c in ctx.doc.state.capabilities:
            if c.name == name:
                self._reinforce(c, ev)
                return
        ctx.doc.add(Capability(id=ctx.next_id("k"), text=s, name=name, assumed=assumed, provenance=self._prov(ev, s, 0.8)))

    def _restriction(self, ctx: _Ctx, ev: Event, s: str) -> None:
        gov = ctx.doc.governance
        if not any(r.rule == "no_hosted_providers" for r in gov.transfer_restrictions):
            gov.transfer_restrictions.append(TransferRestriction(rule="no_hosted_providers", reason=s[:200], source_entity=ev.event_id))
            gov.classification = "restricted"
            gov.policy_flags.append("phi" if re.search(r"\bphi\b|patient", s, re.I) else "restricted_data")
        self._constraint(ctx, ev, s, "hard", 0.95)

    # post-pass -----------------------------------------------------------------
    def _link_dependencies(self, ctx: _Ctx) -> None:
        """Turn 'X waits on / depends on Y' found in questions and progress into edges when missing."""
        for e in list(ctx.doc.state.questions) + list(ctx.doc.state.progress):
            m = DEPENDS.search(e.text)
            if not m:
                continue
            if any(overlap(d.text, e.text) >= 0.8 for d in ctx.doc.state.dependencies):
                continue
            ctx.doc.add(
                Dependency(
                    id=ctx.next_id("x"),
                    text=e.text,
                    source=m.group("a").strip(),
                    target=m.group("b").strip(),
                    provenance=Provenance(source_refs=list(e.provenance.source_refs), origin=e.provenance.origin, extractor=self.name, confidence=0.7, evidence=e.text[:280]),
                )
            )
