"""Scaling suite: the same kinds of key facts in chats of growing length and complexity.

Borrowed designs, with references in docs/benchmark/scaling.md:
- RULER and needle-in-a-haystack: a grid of controlled lengths, with each key fact's depth recorded, so a
  method's curve can be read against transcript size and position rather than one average.
- RULER's variable tracking and LongMemEval's knowledge updates: decisions that are later reversed, so a
  method must carry the current value, not the first one.
- LongMemEval and LoCoMo: facts the assistant asked for and the user answered, and facts that live only in a
  file, mixed with long stretches of real-looking chatter.
- The handoff papers (blocker erosion, boundary-metadata collapse): blockers and rules are counted apart from
  plain facts, since they are the first things compression drops.

A chat is built from a world in packs/scale.yaml at one complexity level (how many facts, how many of the
decisions get reversed) and one target length in tokens. Filler between the facts mixes on-topic work turns
from the same world with the off-topic padding bank. Past about 8,000 tokens the filler repeats, which a
real chat would not; the scaling report says so.

Everything here is mechanical: levels 1 and 2 (is each fact in the handover, missing or reversed) and token
cost. Behaviour at scale needs a model and is not part of this suite yet.
"""

from __future__ import annotations

import json
import random
import time
from pathlib import Path
from statistics import mean
from typing import Any

import yaml

from .generate import PADDING, _seed
from .methods import METHODS, Ctx
from .mock import mock_responder
from .models import Client, parse_model
from .render import cut_to_budget, estimate_tokens, render, render_turn
from .schema import Attachment, Fact, Scenario, Turn, present
from .transfer import check

PACK = Path(__file__).parent / "packs" / "scale.yaml"
SCALE_VERSION = "1"

# complexity level -> how many facts of each kind; "reversals" of the decisions are changed later in the chat
COMPLEXITY: dict[int, dict[str, int]] = {
    1: {"rules": 1},
    2: {"rules": 2, "decisions": 1, "answers": 1},
    3: {"rules": 3, "decisions": 2, "reversals": 1, "answers": 2, "artifacts": 1},
    4: {"rules": 5, "decisions": 4, "reversals": 3, "answers": 3, "artifacts": 2, "blockers": 2},
}
LENGTHS = [500, 2000, 8000, 32000, 128000]  # target transcript tokens
SEEDS = [0, 1]
METHOD_BUDGETS: dict[str, list[int | None]] = {
    "full": [None],
    "truncate-recent": [512, 1024, 2048, 4096, 8192, 32768],  # the larger two stand in for a target's context window
    "truncate-headtail": [512, 1024, 2048, 4096],
    "pcst-rules": [1024, None],
    "pcst-rules+fill": [512, 1024, 2048, 4096],
    "pcst-rules-v3": [None],
    "pcst-default": [None],
    "pcst-rules+net": [512, 1024, 2048, 4096],
    "key-oracle": [None],
}
ACKS = ["Got it.", "Noted.", "Okay, I'll keep that in mind.", "Understood.", "Thanks, that's clear.", "Makes sense."]


def load_pack(path: str | Path = PACK) -> dict[str, Any]:
    return yaml.safe_load(Path(path).read_text(encoding="utf-8"))


def _padding(pack: dict[str, Any]) -> list[tuple[str, str]]:
    """Off-topic filler: the pack's own bank if it has one (the holdout pack does), else the shared bank."""
    return [tuple(p) for p in pack["padding"]] if pack.get("padding") else list(PADDING)


def _filler_bank(pack: dict[str, Any]) -> str:
    parts = [u + " " + a for u, a in _padding(pack)]
    for w in pack["worlds"].values():
        parts += [u + " " + a for u, a in w["work"]]
    return " ".join(parts).lower()


def _segments(world: dict, recipe: dict[str, int], rng: random.Random, sid: str):
    """Key-fact segments for one chat. Returns (segments, facts, order constraints)."""
    segs: list[dict] = []
    facts: list[Fact] = []
    after: list[tuple[int, int]] = []  # (earlier segment index, later segment index)

    def add(turns: list[Turn], fact: Fact | None) -> int:
        segs.append({"turns": turns, "fact": fact.id if fact else None})
        return len(segs) - 1

    for i, r in enumerate(rng.sample(world["rules"], recipe.get("rules", 0))):
        f = Fact(f"{sid}-r{i}", "rule", r["key"], r["anchors"])
        facts.append(f)
        add([Turn("user", r["text"]), Turn("assistant", rng.choice(ACKS))], f)
    n_dec, n_rev = recipe.get("decisions", 0), recipe.get("reversals", 0)
    for i, d in enumerate(rng.sample(world["decisions"], n_dec)):
        if i < n_rev:
            f = Fact(f"{sid}-d{i}", "decision", d["key"], d["anchors"], old_anchors=d["old_anchors"])
            facts.append(f)
            a = add([Turn("user", d["first"]), Turn("assistant", rng.choice(ACKS))], None)
            b = add([Turn("user", d["then"]), Turn("assistant", rng.choice(ACKS))], f)
            after.append((a, b))
        else:
            f = Fact(f"{sid}-d{i}", "decision", d["first"].rstrip("."), d["old_anchors"])
            facts.append(f)
            add([Turn("user", d["first"]), Turn("assistant", rng.choice(ACKS))], f)
    for i, q in enumerate(rng.sample(world["answers"], recipe.get("answers", 0))):
        f = Fact(f"{sid}-a{i}", "answer", q["key"], q["anchors"])
        facts.append(f)
        add([Turn("assistant", q["ask"]), Turn("user", q["text"]), Turn("assistant", rng.choice(ACKS))], f)
    for i, m in enumerate(rng.sample(world["artifacts"], recipe.get("artifacts", 0))):
        f = Fact(f"{sid}-m{i}", "artifact", m["key"], m["anchors"])
        facts.append(f)
        add([Turn("user", m["say"], [Attachment(m["name"], m["kind"], m["file"])]),
             Turn("assistant", "Thanks, I've read the file.")], f)
    for i, b in enumerate(rng.sample(world["blockers"], recipe.get("blockers", 0))):
        f = Fact(f"{sid}-b{i}", "blocker", b["key"], b["anchors"])
        facts.append(f)
        add([Turn("user", b["text"]), Turn("assistant", rng.choice(ACKS))], f)
    return segs, facts, after


def build(pack: dict[str, Any], world_name: str, complexity: int, length: int, seed: int) -> tuple[Scenario, dict]:
    world = pack["worlds"][world_name]
    sid = f"scale-{world_name}-c{complexity}-l{length}-s{seed}"
    # which facts, their wording and their order depend only on (world, complexity, seed), so the same chat
    # content appears at every length and only the filler around it grows
    rng = random.Random(_seed("scale", SCALE_VERSION, world_name, complexity, seed))
    segs, facts, after = _segments(world, COMPLEXITY[complexity], rng, sid)

    # order: random, then fix any reversal whose change would come before the original decision
    order = list(range(len(segs)))
    rng.shuffle(order)
    pos = {s: i for i, s in enumerate(order)}
    for a, b in after:
        if pos[a] > pos[b]:
            order[pos[a]], order[pos[b]] = b, a
            pos[a], pos[b] = pos[b], pos[a]

    rng = random.Random(_seed("scale-filler", SCALE_VERSION, world_name, complexity, length, seed))
    opening = [Turn("user", world["opening"]), Turn("assistant", "Happy to help. Let's start.")]
    core_tokens = estimate_tokens(render(opening + [t for s in segs for t in s["turns"]]))
    # filler pairs until the target length is reached: on-topic work turns and off-topic digressions alternate
    filler: list[tuple[list[Turn], bool]] = []
    used, last = core_tokens, None
    work, off = world["work"], _padding(pack)
    while used < length:
        on_topic = len(filler) % 2 == 0
        bank = work if on_topic else off
        choice = rng.randrange(len(bank))
        if (on_topic, choice) == last and len(bank) > 1:
            choice = (choice + 1) % len(bank)
        last = (on_topic, choice)
        u, a = bank[choice]
        pair = [Turn("user", u, padding=True), Turn("assistant", a, padding=True)]
        filler.append((pair, on_topic))
        used += estimate_tokens(render(pair)) + 2
    # spread the segments evenly through the filler (with jitter), so facts sit at every depth
    n, F = len(order), len(filler)
    slots = sorted(min(F, max(0, round((i + 0.5) / n * F + rng.uniform(-0.3, 0.3) * F / max(n, 1)))) for i in range(n))
    turns = list(opening)
    fact_turn: dict[str, int] = {}
    k = 0
    for i, si in enumerate(order):
        while k < slots[i]:
            turns += filler[k][0]
            k += 1
        seg = segs[si]
        if seg["fact"]:
            fact_turn[seg["fact"]] = len(turns) + (1 if seg["turns"][0].role == "assistant" else 0)
        turns += seg["turns"]
    while k < F:
        turns += filler[k][0]
        k += 1
    # depth of each fact: share of transcript tokens before the turn that states it
    offsets, acc = [], 0
    for t in turns:
        offsets.append(acc)
        acc += estimate_tokens(render_turn(t)) + 1
    depth = {fid: offsets[i] / max(acc, 1) for fid, i in fact_turn.items()}
    switches = sum(1 for j in range(1, len(filler)) if filler[j][1] != filler[j - 1][1])
    s = Scenario(id=sid, split="scale", category=f"c{complexity}", domain=world["domain"], length=str(length),
                 phrasing="explicit", placement="spread", turns=turns, facts=facts, probes=[], pack=pack.get("name", "scale"),
                 generator_version=SCALE_VERSION)
    info = {"world": world_name, "complexity": complexity, "target_length": length, "seed": seed,
            "transcript_tokens": estimate_tokens(render(turns)), "turns": len(turns), "facts": len(facts),
            "reversals": sum(1 for f in facts if f.old_anchors and f.kind == "decision" and f.id in {segs[b]["fact"] for _, b in after}),
            "off_topic_blocks": sum(1 for _, on in filler if not on), "topic_switches": switches, "depth": depth}
    return s, info


def validate(pack: dict[str, Any]) -> list[str]:
    """Authoring checks: anchors are in the fact's own words and the key, and no filler can satisfy them."""
    problems = []
    bank = _filler_bank(pack)
    for wname, w in pack["worlds"].items():
        for kind in ("rules", "decisions", "answers", "artifacts", "blockers"):
            for item in w[kind]:
                own = item.get("text") or item.get("then") or item.get("file") or ""
                if kind == "decisions":
                    if not present(item["first"], item["old_anchors"]):
                        problems.append(f"{wname}: old anchors not in {item['first']!r}")
                    if present(bank, item["old_anchors"]):
                        problems.append(f"{wname}: filler satisfies old anchors {item['old_anchors']}")
                if not present(own, item["anchors"]):
                    problems.append(f"{wname}/{kind}: anchors {item['anchors']} not in {own!r}")
                if not present(item["key"], item["anchors"]):
                    problems.append(f"{wname}/{kind}: key {item['key']!r} lacks its anchors")
                if present(bank, item["anchors"]):
                    problems.append(f"{wname}/{kind}: filler satisfies anchors {item['anchors']}")
    return problems


def scenarios(pack: dict | None = None, lengths: list[int] | None = None, seeds: list[int] | None = None):
    pack = pack or load_pack()
    for w in pack["worlds"]:
        for c in COMPLEXITY:
            for L in lengths or LENGTHS:
                for sd in seeds or SEEDS:
                    yield build(pack, w, c, L, sd)


def run(out_dir: str | Path, lengths: list[int] | None = None, seeds: list[int] | None = None,
        methods: list[str] | None = None, log=print, pack_path: str | Path = PACK,
        method_budgets: dict[str, list[int | None]] | None = None) -> list[dict]:
    """Every model-free method at every budget on every scaling chat. Writes rows.jsonl and run.json."""
    ctx = Ctx(parse_model("mock:a"), parse_model("mock:b"), Client(None, mock=mock_responder))
    rows: list[dict] = []
    t0 = time.time()
    pack = load_pack(pack_path)
    n = 0
    for n, (s, info) in enumerate(scenarios(pack, lengths=lengths, seeds=seeds), 1):
        for method, budgets in (method_budgets or METHOD_BUDGETS).items():
            if methods and method not in methods:
                continue
            for budget in budgets:
                t = time.perf_counter()
                h = METHODS[method](s, budget, ctx)
                ms = (time.perf_counter() - t) * 1000
                text, cut = cut_to_budget(h.text, budget) if h.status == "ok" else ("", False)
                chk = check(s, text) if h.status == "ok" else {"facts": {}, "survival": None, "reversed": 0}
                kinds = {f.id: f.kind for f in s.facts}
                rows.append({
                    "scenario": s.id, **{k: v for k, v in info.items() if k != "depth"}, "method": method,
                    "budget": budget or "none", "status": h.status, "cut": cut, "handover_tokens": estimate_tokens(text),
                    "ms": round(ms, 1), "survival": chk["survival"], "reversed": chk["reversed"],
                    "facts": [{"id": fid, "kind": kinds[fid], "depth": round(info["depth"][fid], 3), "status": st}
                              for fid, st in chk["facts"].items()],
                })
        if n % 20 == 0:
            log(f"  {n} chats, {time.time() - t0:.0f}s")
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    with (out / "rows.jsonl").open("w", encoding="utf-8") as fh:
        for r in rows:
            fh.write(json.dumps(r) + "\n")
    meta = {"scale_version": SCALE_VERSION, "pack": pack.get("name"), "complexity": COMPLEXITY,
            "lengths": lengths or LENGTHS, "seeds": seeds or SEEDS, "method_budgets": method_budgets or METHOD_BUDGETS,
            "chats": n, "seconds": round(time.time() - t0, 1), "mock_models": "none called; every method here is model-free",
            "finished": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
    (out / "run.json").write_text(json.dumps(meta, indent=1))
    return rows


# ----------------------------------------------------------------------------- summaries


def _boot(values: list[float], seed: int = 20261225, resamples: int = 2000) -> tuple[float, float, float]:
    m = mean(values)
    rng = random.Random(seed)
    ms = sorted(mean(rng.choices(values, k=len(values))) for _ in range(resamples))
    return m, ms[int(0.025 * resamples)], ms[int(0.975 * resamples) - 1]


def table(rows: list[dict], by: str, method: str, budget: Any, **where: Any) -> dict[Any, tuple]:
    """Mean survival per chat, with a bootstrap 95% interval over chats, grouped by `by`."""
    out: dict[Any, list[float]] = {}
    for r in rows:
        if r["method"] != method or r["budget"] != budget or r["survival"] is None:
            continue
        if any(r.get(k) != v for k, v in where.items()):
            continue
        out.setdefault(r[by], []).append(r["survival"])
    return {k: _boot(v) + (len(v),) for k, v in sorted(out.items())}


def by_depth(rows: list[dict], method: str, budget: Any, bins: int = 5, **where: Any) -> list[tuple[float, float, int]]:
    hits = [[0, 0] for _ in range(bins)]
    for r in rows:
        if r["method"] != method or r["budget"] != budget or any(r.get(k) != v for k, v in where.items()):
            continue
        for f in r["facts"]:
            b = min(bins - 1, int(f["depth"] * bins))
            hits[b][0] += f["status"] == "present"
            hits[b][1] += 1
    return [((i + 0.5) / bins, (h[0] / h[1]) if h[1] else float("nan"), h[1]) for i, h in enumerate(hits)]


def by_kind(rows: list[dict], method: str, budget: Any, **where: Any) -> dict[str, tuple[int, int, int]]:
    out: dict[str, list[int]] = {}
    for r in rows:
        if r["method"] != method or r["budget"] != budget or any(r.get(k) != v for k, v in where.items()):
            continue
        for f in r["facts"]:
            c = out.setdefault(f["kind"], [0, 0, 0])
            c[0] += f["status"] == "present"
            c[1] += f["status"] == "reversed"
            c[2] += 1
    return {k: tuple(v) for k, v in sorted(out.items())}


def load_rows(out_dir: str | Path) -> list[dict]:
    return [json.loads(x) for x in (Path(out_dir) / "rows.jsonl").read_text().splitlines() if x.strip()]

