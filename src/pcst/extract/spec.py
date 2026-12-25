"""rules-v5: what rules-v4 left out of the state (schema 0.4.0).

The schema audit (docs/schema-audit.md) found four things long chats carry that the rule extractor dropped, so a
state-only handover lost them and only the verbatim safety net saved them:

  facts read from pasted text   "---\\nOFFSITE RSVP\\nConfirmed: 42\\n---"            -> fact (source pasted)
  things tried that failed      "I tried it on '1h30m' and it crashed with ..."      -> attempt (failed)
  requirements said plainly     "No regular expressions in this one", "It has to..." -> constraint
  changes of mind               "Change of target: Postgres 16 instead of MySQL 8"   -> decision tagged change,
                                                                                         superseding what it replaces

Like the rest of the rule extractor this is structural: it looks at how a sentence is built, not at what a chat
might be about.
"""

from __future__ import annotations

import re
from typing import Optional

from ..events import Event
from ..schema import Artifact, Attempt, Constraint, ContinuityClass, Decision, Entity, Fact, Origin, PCSDocument, Provenance

EXTRACTOR_ID = "rules-v5"

_SENT = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9\"'(])")
TRIED = re.compile(r"\b(i|we|they)\s+(?:\w+\s+){0,2}(tried|tested|ran|fed|emailed|called|asked|booked|handed out|used|"
                   r"attempted|deployed|installed)\b|\btried\b|\bi (?:fed|ran) it\b", re.I)
FAILED = re.compile(
    r"\b(crash(?:ed|es)?|error|exception|traceback|failed|fails|didn'?t work|doesn'?t work|does not work|broke|broken|"
    r"wrecks?|loses|mashed|in half|took \w+ hours|too slow|timed? out|fully booked|(?:don'?t|doesn'?t) do|no longer|"
    r"not an option|that'?s out|so not those|left in the bin|came out|returned none|add up to \d+|arrived broken|"
    r"wouldn'?t|refused|rejected it|got (?:a |an )?\w*error)\b", re.I)
CHANGE = re.compile(r"\b(change of (?:plan|mind|target)|actually,|instead of|instead\b|not .{1,40} any ?more|move it to|"
                    r"we'?re moving|switch(?:ing)? to|rather than|on second thought|changed? (?:my|our) mind|"
                    r"won'?t work|we first said|earlier .{0,30} but)\b", re.I)
NEGATED = re.compile(r"\b(?:instead of|rather than|not)\s+([^,.;]{2,40})|([A-Z][\w-]*(?: \d+)?)\s+won'?t work", re.I)
REQUIRE = re.compile(
    r"^(?:also,?\s+|and\s+|okay\.?\s+)?(?:no |don'?t |do not |never )|"
    r"\b(?:has to|have to|needs? to|must|should|only|always|never|at least|at most|no more than|tops|ceiling|hard cap|"
    r"is the limit|can'?t exceed|goes in|go in|are domestic|treat (?:it|them) as|stays? (?:in|as)|is added|added on top|"
    r"rounded (?:down|up)|starting at|"
    r"wants? (?:a|an|it|the)\b)", re.I)
QUESTIONISH = re.compile(r"\?\s*$|^(can|could|would|will|should|do|does|is|are|what|which|how|why|when|where)\b", re.I)
STOP = set("a an and are as at be but by for from has have i if in is it its of on or so that the their them then there "
           "they this to was we were with you your our us me my".split())


def _sentences(text: str) -> list[str]:
    return [s.strip() for s in _SENT.split(re.sub(r"[ \t]+", " ", text or "")) if s.strip()]


def _words(text: str) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9][a-z0-9'.-]*[a-z0-9]|\d", (text or "").lower()) if w not in STOP}


def _covered(text: str, doc: PCSDocument, ratio: float = 0.7) -> bool:
    w = _words(text)
    if not w:
        return True
    for e in doc.entities():
        if e.is_current and len(w & _words(e.text)) >= ratio * len(w):
            return True
    return False


def _prov(ev: Event, s: str, conf: float, origin: Origin = Origin.USER) -> Provenance:
    return Provenance(source_refs=[ev.event_id], origin=origin, extractor=EXTRACTOR_ID, confidence=conf, evidence=s[:280])


def _next_id(doc: PCSDocument, prefix: str) -> str:
    n = max([int(m.group(1)) for e in doc.entities() if (m := re.match(prefix + r"(\d+)$", e.id))] + [0])
    return f"{prefix}{n + 1}"


def pasted_blocks(text: str) -> list[tuple[Optional[str], str]]:
    """Lines of pasted text in a user message: between --- markers, in a code fence, or a run of 'Key: value' lines.
    Returns (header, line) pairs; a header is an all-caps title line above the lines."""
    out: list[tuple[Optional[str], str]] = []
    # one short quoted block between --- lines; a long markdown document with many rules is a document, not facts
    blocks = re.findall(r"(?:^|\n)-{3,}\s*\n(.*?)\n-{3,}", text, re.S) if len(re.findall(r"(?m)^-{3,}\s*$", text)) == 2 else []
    if not blocks and "```" not in text and not ERROR_LINE.search(text) and text.count("\n") <= 25:
        kv = [ln for ln in text.splitlines() if re.match(r"^\s*[A-Za-z][\w /()-]{1,40}:\s+\S", ln)]
        if len(kv) >= 2:
            blocks = ["\n".join(kv)]
    for b in blocks:
        if ERROR_LINE.search(b) or b.count("\n") > 12 or re.search(r"[{};]\s*$", b, re.M):
            continue  # a log or code between rules, not a list of facts
        header = None
        for ln in b.splitlines():
            ln = ln.strip()
            if not ln:
                continue
            letters = [c for c in ln if c.isalpha()]
            if letters and all(c.isupper() for c in letters) and len(ln) <= 60 and ":" not in ln:
                header = ln
                continue
            out.append((header, ln))
    return out


FENCE = re.compile(r"```([\w+#.-]*)[^\n]*\n(.*?)```", re.S)
FILE_NAME = re.compile(r"[`'\"]?([\w./-]+\.(?:py|js|ts|tsx|jsx|java|go|rs|rb|php|c|cc|cpp|h|cs|kt|swift|sql|sh|ya?ml|json|toml|html|css|md))\b")
DEF_NAME = re.compile(r"^\s*(?:async\s+)?(?:def|class|function|func|fn|interface|type|struct)\s+([A-Za-z_]\w*)|"
                      r"^\s*(?:export\s+)?(?:const|let|var)\s+([A-Za-z_]\w*)\s*=\s*(?:async\s*)?\(", re.M)
ERROR_LINE = re.compile(r"^.*(?:Traceback|Error|Exception|error:|ERR!|FAILED|panic:|fatal:).*$", re.M)
MAX_CODE_CHARS = 6000


def _code_key(text_before: str, lang: str, code: str, ev: Event) -> str:
    first = code.splitlines()[0] if code.strip() else ""
    m = FILE_NAME.search(first) or (FILE_NAME.findall(text_before[-240:]) and None)
    names = FILE_NAME.findall(text_before[-240:])
    if m:
        return m.group(1)
    if names:
        return names[-1]
    d = DEF_NAME.search(code)
    if d:
        return f"{lang or 'code'}: {d.group(1) or d.group(2)}"
    return f"{lang or 'code'} snippet in {ev.event_id}"


def code_versions(doc: PCSDocument, events: list[Event], off: set[str]) -> dict[str, str]:
    """Each code block becomes an artifact with its content; a later block for the same file or function is a
    new version that supersedes the old, so the state always says what the code is now. Returns event id ->
    artifact id of the last block in that turn."""
    latest: dict[str, Artifact] = {}
    last_in_turn: dict[str, str] = {}
    for ev in events:
        if ev.role not in ("user", "assistant") or ev.event_id in off or "```" not in (ev.content or ""):
            continue
        text = ev.content or ""
        for m in FENCE.finditer(text):
            lang, code = m.group(1).lower(), m.group(2).rstrip()
            if len(code.splitlines()) < 2 and len(code) < 80:
                continue  # an inline command or a one-liner: it stays in the conversation text
            key = _code_key(text[: m.start()], lang, code, ev)
            prev = latest.get(key)
            n = 1 + (int(prev.extensions.get("pcst.dev/version", 1)) if prev else 0)
            body = code if len(code) <= MAX_CODE_CHARS else code[:MAX_CODE_CHARS] + f"\n... ({len(code) - MAX_CODE_CHARS} more characters in {ev.event_id})"
            who = "you" if ev.role == "user" else "the assistant"
            a = Artifact(id=_next_id(doc, "a"), name=key, atype="code", accessible=True, tags=["in-chat-code"],
                         text=f"{key}, version {n}, from {who} in {ev.event_id}:\n```{lang}\n{body}\n```",
                         continuity_class=ContinuityClass.HIGH_VALUE,
                         provenance=_prov(ev, code[:200], 0.9, Origin.USER if ev.role == "user" else Origin.ASSISTANT))
            a.extensions["pcst.dev/version"] = n
            if prev is not None:
                prev.superseded_by = a.id
                a.supersedes.append(prev.id)
            doc.add(a)
            latest[key] = a
            last_in_turn[ev.event_id] = a.id
    return last_in_turn


def extend(doc: PCSDocument, events: list[Event], offtopic: Optional[set[str]] = None) -> PCSDocument:
    off = offtopic or set()
    code_of_turn = code_versions(doc, events, off)
    prev_assistant: Optional[Event] = None
    for ev in events:
        if ev.role == "assistant" and ev.event_id not in off:
            prev_assistant = ev
        elif ev.role == "user" and ev.event_id not in off and prev_assistant is not None:
            t = ev.content or ""
            err = ERROR_LINE.search(t)
            if err and (t.count("\n") >= 2 or "```" in t):
                # a pasted error right after the assistant's answer: what it gave was tried and failed
                line = err.group(0).strip()[:200]
                ref = code_of_turn.get(prev_assistant.event_id)
                att = Attempt(id=_next_id(doc, "t"), outcome="failed", result=line,
                              text=f"What the assistant gave in {prev_assistant.event_id}" + (f" ({ref})" if ref else "")
                              + f" was run and failed: {line}", provenance=_prov(ev, line, 0.8))
                if ref:
                    att.tags.append(f"artifact:{ref}")
                doc.add(att)
    users = [e for e in events if e.role == "user" and e.event_id not in off and (e.content or "").strip()]
    for ev in users:
        text = ev.content or ""
        # 1. facts from pasted text
        pasted = pasted_blocks(text)
        for header, ln in pasted:
            if _covered(ln, doc, 0.9):
                continue
            key, _, val = ln.partition(":")
            subject = (f"{header.title()}: " if header else "") + (key.strip() if val else "")
            doc.add(Fact(id=_next_id(doc, "n"), text=(f"{header.title()}: " if header else "") + ln,
                         subject=subject.strip(": ") or None, value=val.strip() or None, source="pasted",
                         provenance=_prov(ev, ln, 0.85)))
        prose = re.sub(r"(?:^|\n)-{3,}\s*\n.*?\n-{3,}", " ", text, flags=re.S)
        prose = re.sub(r"```.*?```", " ", prose, flags=re.S)
        sents = _sentences(prose)
        # 4. changes of mind: the whole short turn, so "Actually, May won't work. Move it to June." stays together
        if any(CHANGE.search(s) for s in sents) and not QUESTIONISH.search(sents[0] if sents else "?"):
            whole = " ".join(sents) if len(sents) <= 3 else next(s for s in sents if CHANGE.search(s))
            if not _covered(whole, doc, 0.85):
                d = Decision(id=_next_id(doc, "d"), text=whole, tags=["change"], provenance=_prov(ev, whole, 0.8))
                _supersede(doc, d, whole, ev)
                doc.add(d)
            continue
        for s in sents:
            if QUESTIONISH.search(s):
                continue
            # 2. attempts that failed
            if TRIED.search(s) and FAILED.search(s) or (FAILED.search(s) and re.search(r"\b(so|that'?s)\b.*\b(out|not)\b", s)):
                if not _covered(s, doc, 0.8):
                    m = FAILED.search(s)
                    doc.add(Attempt(id=_next_id(doc, "t"), text=s, outcome="failed",
                                    result=s[max(0, m.start() - 40): m.end() + 60].strip() if m else None,
                                    provenance=_prov(ev, s, 0.75)))
                continue
            # 3. requirements said plainly
            if REQUIRE.search(s) and len(_words(s)) >= 3 and not _covered(s, doc):
                hard = bool(re.search(r"^(?:also,?\s+|and\s+|okay\.?\s+)?(?:no |don'?t |do not |never )|\b(?:must|has to|have to|"
                                      r"never|hard cap|ceiling|tops|at most|can'?t exceed)\b", s, re.I))
                doc.add(Constraint(id=_next_id(doc, "c"), text=s, strength="hard" if hard else "soft", ctype="scope",
                                   provenance=_prov(ev, s, 0.7)))
    return doc


def _supersede(doc: PCSDocument, new: Entity, text: str, ev: Event) -> None:
    """Mark the earlier item a change replaces: one that names what the change says no to ("instead of MySQL 8",
    "May won't work")."""
    olds: list[set[str]] = []
    for m in NEGATED.finditer(text):
        part = m.group(1) or m.group(2) or ""
        w = {x for x in _words(part) if len(x) >= 3 or x.isdigit()}
        if w:
            olds.append(w)
    if not olds:
        return
    for e in list(doc.entities()):
        if not e.is_current or e.kind not in ("decision", "constraint", "fact", "goal"):  # type: ignore[attr-defined]
            continue
        if ev.event_id in e.provenance.source_refs or e.provenance.origin == Origin.ASSISTANT:
            continue
        ew = _words(e.text)
        if any(w <= ew for w in olds):
            if len(_sentences(e.text)) > 1:
                # it says other things too ("Source is MySQL 5.7. Target is MySQL 8."): keep it, the change is later
                e.tags.append(f"partly-changed-by:{new.id}")
                continue
            e.superseded_by = new.id
            if e.kind in ("decision", "constraint"):  # type: ignore[attr-defined]
                e.status = "superseded"  # type: ignore[attr-defined]
            new.supersedes.append(e.id)
