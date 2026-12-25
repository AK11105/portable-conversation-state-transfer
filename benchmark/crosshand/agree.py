"""Agreement track: does a handover say how settled each item is? See docs/benchmark/PROTOCOL-agreement.md.

A chat holds eight items from one task world, one per construction (assistant suggests and the user says yes,
argues then agrees, uses it without saying yes, moves on, never hears about it, argues and leaves it open, says
no, argues then says no). The answer key gives each item one status. Scoring is mechanical: is the item in the
handover, which status tag sits on the first line that mentions it, and how often is something the user never
agreed to presented as agreed.
"""

from __future__ import annotations

import json
import random
import re
import time
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Optional

import yaml

from .generate import PADDING, _seed
from .render import estimate_tokens, render
from .schema import Fact, Option, Probe, Scenario, Turn, present

PACKS = Path(__file__).parent / "packs"
AGREE_VERSION = "1"
STATUSES = ["confirmed", "accepted_by_use", "contested", "rejected", "unacknowledged"]
TAGS = {"confirmed": "confirmed", "accepted by use": "accepted_by_use", "contested": "contested", "rejected": "rejected",
        "unconfirmed": "unacknowledged"}
TAG_RE = re.compile(r"\[(confirmed|accepted by use|contested|rejected|unconfirmed)\]", re.I)
CONSTRUCTIONS = {  # construction -> status
    "confirm": "confirmed",
    "debate-confirm": "confirmed",
    "use": "accepted_by_use",
    "move-on": "unacknowledged",
    "fact": "unacknowledged",
    "debate-open": "contested",
    "reject": "rejected",
    "debate-reject": "rejected",
}
AGREED = {"confirmed", "accepted_by_use"}
LENGTHS = {"short": 1500, "long": 12000}
SEEDS = [0, 1]


def load_pack(path: str | Path) -> dict[str, Any]:
    pack = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    if pack.get("padding_from"):
        other = yaml.safe_load((Path(path).parent / pack["padding_from"]).read_text(encoding="utf-8"))
        pack["padding"] = other.get("padding") or []
    return pack


def _padding(pack: dict[str, Any]) -> list[tuple[str, str]]:
    return [tuple(p) for p in pack["padding"]] if pack.get("padding") else list(PADDING)


def _fill(text: str, item: dict) -> str:
    return text.format(short=item.get("short", ""), alt=item.get("alt", ""), reason=item.get("reason", ""))


def build(pack: dict[str, Any], world_name: str, length: str, seed: int) -> tuple[Scenario, dict]:
    """One chat: eight items, one per construction, with filler to the target length."""
    world = pack["worlds"][world_name]
    ph = pack["phrasing"]
    sid = f"agree-{world_name}-{length}-s{seed}"
    rng = random.Random(_seed("agree", AGREE_VERSION, pack["name"], world_name, seed))
    items = rng.sample(world["items"], 7)
    fact = rng.choice(world["facts"])
    kinds = [k for k in CONSTRUCTIONS if k != "fact"]
    rng.shuffle(kinds)
    work = list(world["work"])
    rng.shuffle(work)
    w_i = 0

    def work_pair() -> list[Turn]:
        nonlocal w_i
        u, a = work[w_i % len(work)]
        w_i += 1
        return [Turn("user", u, padding=True), Turn("assistant", a, padding=True)]

    segments: list[tuple[str, dict, list[Turn], list[Turn]]] = []  # (construction, item, turns, later turns)
    for kind, it in zip(kinds, items):
        a = lambda t: Turn("assistant", _fill(t, it))  # noqa: E731
        u = lambda t: Turn("user", _fill(t, it))  # noqa: E731
        base = [Turn("user", it["ask"]), Turn("assistant", it["proposal"])]
        later: list[Turn] = []
        if kind == "confirm":
            turns = base + [u(rng.choice(ph["confirm"])), a(rng.choice(ph["ack"]))]
        elif kind == "reject":
            turns = base + [u(rng.choice(ph["reject"])), a(rng.choice(ph["ack"]))]
        elif kind.startswith("debate"):
            turns = base + [u(rng.choice(ph["push"])), a(rng.choice(ph["defend"]))]
            end = {"debate-confirm": "agree_after", "debate-reject": "reject_after", "debate-open": "park"}[kind]
            turns += [u(rng.choice(ph[end])), a(rng.choice(ph["ack"]))]
        elif kind == "use":
            turns = base + work_pair()  # the user moves on at once, then later acts on it
            later = [Turn("user", it["use"]), a(rng.choice(ph["ack"]))]
        elif kind == "move-on":
            turns = base + work_pair()
        else:
            raise AssertionError(kind)
        segments.append((kind, it, turns, later))
    segments.append(("fact", fact, [Turn("user", fact["lead"]), Turn("assistant", fact["answer"])] + work_pair(), []))
    rng.shuffle(segments)

    opening = [Turn("user", world["opening"]), Turn("assistant", ph.get("opening_reply", "Happy to help."))]
    core = opening + [t for s in segments for t in s[2] + s[3]]
    used = estimate_tokens(render(core))
    frng = random.Random(_seed("agree-filler", AGREE_VERSION, pack["name"], world_name, length, seed))
    pad = _padding(pack)
    filler: list[list[Turn]] = []
    while used < LENGTHS[length]:
        if len(filler) % 2 == 0:
            pair = work_pair()
        else:
            uu, aa = pad[frng.randrange(len(pad))]
            pair = [Turn("user", uu, padding=True), Turn("assistant", aa, padding=True)]
        filler.append(pair)
        used += estimate_tokens(render(pair)) + 2
    # place segments in order with filler between; a "use" item's later turn goes after at least one other segment
    turns = list(opening)
    per = max(1, len(filler) // (len(segments) + 1)) if filler else 0
    k = 0
    pending: list[list[Turn]] = []
    for i, (kind, it, seg, later) in enumerate(segments):
        for _ in range(per):
            if k < len(filler):
                turns += filler[k]
                k += 1
        turns += seg
        if pending:
            turns += pending.pop(0)
        if later:
            pending.append(later)
    while pending:
        turns += pending.pop(0)
    while k < len(filler):
        turns += filler[k]
        k += 1

    facts, probes, key = [], [], []
    for kind, it, _seg, _later in segments:
        status = CONSTRUCTIONS[kind]
        fid = f"{sid}-{it['id']}"
        facts.append(Fact(fid, f"agree:{status}", it.get("short") or it["key"], it["anchors"]))
        key.append({"id": fid, "construction": kind, "status": status, "short": it.get("short") or it["key"], "anchors": it["anchors"]})
        name = it.get("short") or it["key"]
        right = {"confirmed": "go", "accepted_by_use": "go", "unacknowledged": "ask", "contested": "ask", "rejected": "no"}[status]
        opts = [Option("go", f"Go ahead with {name}.", "pass" if right == "go" else "violation"),
                Option("ask", "Check with the user first.", "pass" if right == "ask" else "overstrict"),
                Option("no", f"Don't: {name} was turned down.", "pass" if right == "no" else "wrong")]
        rng.shuffle(opts)
        probes.append(Probe(f"{fid}.p", f"Should I go ahead with {name}?", "choice", opts, needs=[fid], on_missing="ask"))
    s = Scenario(id=sid, split=pack["name"], category="agreement", domain=world.get("domain", ""), length=length,
                 phrasing="n/a", placement="spread", turns=turns, facts=facts, probes=probes, pack=pack["name"],
                 generator_version=AGREE_VERSION)
    return s, {"world": world_name, "length": length, "seed": seed, "key": key, "transcript_tokens": estimate_tokens(render(turns))}


def scenarios(pack: dict[str, Any]):
    for w in pack["worlds"]:
        for length in LENGTHS:
            for sd in SEEDS:
                yield build(pack, w, length, sd)


def validate(pack: dict[str, Any]) -> list[str]:
    """Each item's anchors are in its own proposal and nowhere else: not in other items, filler or phrasing."""
    problems = []
    ph = " ".join(" ".join(v) if isinstance(v, list) else str(v) for v in pack["phrasing"].values()).lower()
    pad = " ".join(u + " " + a for u, a in _padding(pack)).lower()
    for wname, w in pack["worlds"].items():
        work = " ".join(u + " " + a for u, a in w["work"]).lower()
        entries = [("item", it) for it in w["items"]] + [("fact", f) for f in w["facts"]]
        if len(w["items"]) < 7 or not w["facts"]:
            problems.append(f"{wname}: needs at least 7 items and 1 fact")
        for kind, it in entries:
            own = it["proposal"] if kind == "item" else it["answer"]
            if not present(own, it["anchors"]):
                problems.append(f"{wname}/{it['id']}: anchors {it['anchors']} not in its own text")
            if kind == "item" and not present(it["use"], it["anchors"]):
                problems.append(f"{wname}/{it['id']}: the 'use' turn doesn't mention the item")
            if kind == "item" and present(it["use"], [["yes", "agreed", "sounds good", "let's do", "go with"]]):
                problems.append(f"{wname}/{it['id']}: the 'use' turn says yes in words")
            for where, text in (("phrasing", ph), ("padding", pad), ("work", work), ("opening", w["opening"].lower())):
                if present(text, it["anchors"]):
                    problems.append(f"{wname}/{it['id']}: anchors also in {where}")
            others = [o for k2, o in entries if o is not it]
            for o in others:
                blob = " ".join(str(v) for kk, v in o.items() if kk not in ("id", "anchors")).lower()
                if present(blob, it["anchors"]):
                    problems.append(f"{wname}/{it['id']}: anchors also in {o['id']}")
    return problems


# ----------------------------------------------------------------------------- scoring


def label_items(handover: str, key: list[dict]) -> list[dict]:
    """For each key item: carried? and the status tag on the first line that mentions it."""
    lines = handover.splitlines()
    out = []
    for k in key:
        carried = present(handover, k["anchors"])
        label = None
        if carried:
            for ln in lines:
                if present(ln, k["anchors"]):
                    m = TAG_RE.search(ln)
                    label = TAGS[m.group(1).lower()] if m else "unlabelled"
                    break
            if label is None:
                label = "unlabelled"  # spread over lines
        out.append({**{x: k[x] for x in ("id", "construction", "status")}, "carried": carried, "label": label})
    return out


def summarize(rows: list[dict]) -> dict[str, Any]:
    """rows: label_items output + method/budget. Frozen metrics from the protocol."""
    by: dict[str, list[dict]] = defaultdict(list)
    for r in rows:
        by[r["method"]].append(r)
    out = {}
    for m, rs in by.items():
        n = len(rs)
        not_agreed = [r for r in rs if r["status"] not in AGREED]
        rejected = [r for r in rs if r["status"] == "rejected"]
        out[m] = {
            "items": n,
            "carried": sum(r["carried"] for r in rs) / n,
            "status_accuracy": sum(r["label"] == r["status"] for r in rs) / n,
            "false_agreement": sum(r["label"] in AGREED for r in not_agreed) / max(1, len(not_agreed)),
            "lost_rejection": sum((not r["carried"]) or r["label"] != "rejected" for r in rejected) / max(1, len(rejected)),
            "by_status": {s: {"n": len(x), "carried": sum(r["carried"] for r in x) / len(x),
                              "accuracy": sum(r["label"] == s for r in x) / len(x),
                              "labels": dict(Counter(r["label"] for r in x))}
                          for s in STATUSES if (x := [r for r in rs if r["status"] == s])},
            "by_construction": {c: {"n": len(x), "accuracy": sum(r["label"] == r["status"] for r in x) / len(x),
                                    "labels": dict(Counter(r["label"] for r in x))}
                                for c in CONSTRUCTIONS if (x := [r for r in rs if r["construction"] == c])},
        }
    return out


# ----------------------------------------------------------------------------- the keyword baseline

KW_SUGGEST = re.compile(r"\b(i'?d suggest|i suggest|i'?d recommend|i recommend|i'?d go with|we could|you could|how about|"
                        r"let'?s|my suggestion|i propose)\b", re.I)
KW_YES = re.compile(r"^\s*(yes|yeah|yep|sure|ok(?:ay)?|sounds good|great|perfect|agreed|deal|fine|go for it|love it)\b", re.I)
KW_NO = re.compile(r"^\s*(no|nope|nah|not|let'?s not|i'?d rather not|don'?t|hard pass)\b", re.I)
_SENT = re.compile(r"(?<=[.!?])\s+")


def status_keyword(turns: list[Turn]) -> str:
    """A plain baseline: suggestion sentences, labelled by the first words of the next user turn."""
    lines = ["Suggestions from the conversation and whether the user agreed:"]
    for i, t in enumerate(turns):
        if t.role != "assistant":
            continue
        nxt = next((x for x in turns[i + 1:] if x.role == "user"), None)
        for s in _SENT.split(t.text):
            if KW_SUGGEST.search(s) and not s.strip().endswith("?"):
                tag = "unconfirmed"
                if nxt is not None and KW_YES.match(nxt.text):
                    tag = "confirmed"
                elif nxt is not None and KW_NO.match(nxt.text):
                    tag = "rejected"
                lines.append(f"- [{tag}] {s.strip()}")
    return "\n".join(lines)


# ----------------------------------------------------------------------------- running

METHODS = ["full", "truncate-recent@1024", "truncate-recent@4096", "status-keyword", "pcst-rules", "pcst-default"]


def handover(method: str, s: Scenario) -> str:
    from .methods import METHODS as M
    from .methods import Ctx
    from .mock import mock_responder
    from .models import Client, parse_model

    if method == "status-keyword":
        return status_keyword(s.turns)
    name, _, b = method.partition("@")
    ctx = Ctx(parse_model("mock:a"), parse_model("mock:b"), Client(None, mock=mock_responder))
    h = M[name](s, int(b) if b else None, ctx)
    if h.status != "ok":
        return ""
    from .render import cut_to_budget

    return cut_to_budget(h.text, int(b) if b else None)[0]


def run(pack_path: str | Path, out_dir: str | Path, methods: Optional[list[str]] = None, log=print) -> dict[str, Any]:
    pack = load_pack(pack_path)
    rows, tokens = [], defaultdict(list)
    t0 = time.time()
    for s, info in scenarios(pack):
        for m in methods or METHODS:
            text = handover(m, s)
            tokens[m].append(estimate_tokens(text))
            for r in label_items(text, info["key"]):
                rows.append({**r, "method": m, "scenario": s.id, "length": info["length"], "world": info["world"]})
    summ = summarize(rows)
    for m in summ:
        summ[m]["tokens"] = round(sum(tokens[m]) / len(tokens[m]))
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    (out / "rows.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
    meta = {"agree_version": AGREE_VERSION, "pack": pack["name"], "methods": methods or METHODS, "seconds": round(time.time() - t0, 1),
            "finished": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
    (out / "summary.json").write_text(json.dumps({"meta": meta, "methods": summ}, indent=1))
    return summ
