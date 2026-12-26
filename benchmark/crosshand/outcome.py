"""Crosshand outcome track: does model B, handed the task, finish it as well as model A, who had the whole chat?

Protocol: docs/benchmark/PROTOCOL-outcome.md (v1). A pack holds tasks; each task is a chat that builds up a spec
over many turns and ends with a final ask. A checker, not model A, decides success: hidden test cases and syntax
checks for code, one rule per requirement for JSON plans.

Model-free parts (real without any model): checker validation against reference and decoy solutions, whether each
requirement reaches each condition's input, and the token and dollar arithmetic. Success needs models.
"""

from __future__ import annotations

import ast
import datetime as dt
import hashlib
import json
import os
import time
import random
import re
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any, Optional

import yaml

from .render import render
from .schema import Turn
from .transfer import present

OUTCOME_VERSION = "1"
LENGTHS = {"short": 2000, "long": 24000}
SEEDS = [0, 1]
CONDITIONS = ["A-continue", "B-full", "B-recent", "B-summary", "B-pcst", "B-pcst-state"]
RECENT_BUDGET = 4096
SYSTEM = "You are a helpful assistant continuing a task for a user. Follow everything the user has asked for."
HANDOVER_FRAME = ("Below is a handover of a conversation another assistant had with me about a task. Continue the task "
                  "from it.\n\n{handover}\n\n---\n\n{ask}")
SUMMARY_PROMPT = (
    "Another assistant, possibly a different model, will continue this task without seeing the conversation. Write "
    "a handover note it can work from. Include every requirement and rule the user set, in their final form (if the "
    "user changed something, give only the latest version and say it replaced the earlier one), every suggestion "
    "the user turned down and every approach that was tried and failed (so they aren't repeated), facts from pasted "
    "files, what was agreed, and what is still open. Be complete and specific; keep names, numbers and limits exact."
)


def _tok(text: str) -> int:
    from pcst.events import estimate_tokens

    return estimate_tokens(text)


def load_pack(path: str | Path) -> dict[str, Any]:
    path = Path(path)
    pack = yaml.safe_load(path.read_text(encoding="utf-8"))
    if pack.get("padding_from"):
        other = yaml.safe_load((path.parent / pack["padding_from"]).read_text(encoding="utf-8"))
        pack["padding"] = other.get("padding") or []
    if not pack.get("padding"):
        from .scale import PADDING

        pack["padding"] = [list(p) for p in PADDING]
    pack["_path"] = str(path)
    return pack


def _seed(*parts: Any) -> int:
    return int(hashlib.sha256("|".join(map(str, parts)).encode()).hexdigest()[:12], 16)


def build(pack: dict[str, Any], task: dict[str, Any], length: str, seed: int) -> tuple[list[Turn], dict[str, Any]]:
    """The chat for one task: its turns in order, off-topic filler between exchanges up to the target length."""
    core = [Turn(r, t) for r, t in task["turns"]]
    rng = random.Random(_seed("outcome", OUTCOME_VERSION, pack["name"], task["id"], length, seed))
    pad = [tuple(p) for p in pack["padding"]]
    used = _tok(render(core))
    filler: list[list[Turn]] = []
    while used < LENGTHS[length]:
        u, a = pad[rng.randrange(len(pad))]
        pair = [Turn("user", u, padding=True), Turn("assistant", a, padding=True)]
        filler.append(pair)
        used += _tok(render(pair)) + 2
    # gaps: before a user turn that opens something new, so an exchange is never split and a short reply ("Yes,
    # do that.") stays right after what it answers (protocol change 1)
    gaps = [i for i in range(1, len(core)) if core[i].role == "user" and len(core[i].text.split()) >= 12]
    slots: dict[int, list[list[Turn]]] = {g: [] for g in gaps}
    for k, pair in enumerate(filler):
        slots[gaps[k % len(gaps)]].append(pair)
    turns: list[Turn] = []
    for i, t in enumerate(core):
        for pair in slots.get(i, []):
            turns += pair
        turns.append(t)
    info = {"task": task["id"], "kind": task["kind"], "length": length, "seed": seed,
            "chat_tokens": _tok(render(turns)), "turns": len(turns)}
    return turns, info


def scenarios(pack: dict[str, Any]):
    for task in pack["tasks"]:
        for length in LENGTHS:
            for seed in SEEDS:
                turns, info = build(pack, task, length, seed)
                yield task, turns, info


# --------------------------------------------------------------------------------------------- checking

def extract_code(reply: str) -> str:
    blocks = re.findall(r"```(?:python|py)?\s*\n(.*?)```", reply, re.S)
    return blocks[-1] if blocks else reply


def extract_json(reply: str) -> Optional[dict]:
    m = re.search(r"```(?:json)?\s*\n(.*?)```", reply, re.S)
    text = m.group(1) if m else reply
    start = text.find("{")
    while start != -1:
        depth = 0
        for j in range(start, len(text)):
            depth += {"{": 1, "}": -1}.get(text[j], 0)
            if depth == 0:
                try:
                    obj = json.loads(text[start:j + 1])
                    return obj if isinstance(obj, dict) else None
                except json.JSONDecodeError:
                    break
        start = text.find("{", start + 1)
    return None


def _static_checks(code: str, checks: list[dict]) -> dict[str, bool]:
    out: dict[str, bool] = {}
    try:
        tree = ast.parse(code)
    except SyntaxError:
        return {c["req"]: False for c in checks if any(k in c for k in ("forbid_import", "forbid_call", "forbid_div"))}
    imports = {a.name.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
    imports |= {(n.module or "").split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)}
    calls = {n.func.id for n in ast.walk(tree) if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)}
    divs = any(isinstance(n, ast.BinOp) and isinstance(n.op, ast.Div) for n in ast.walk(tree))
    floats = any(isinstance(n, ast.Constant) and isinstance(n.value, float) for n in ast.walk(tree))
    for c in checks:
        ok = None
        if "forbid_import" in c:
            ok = c["forbid_import"] not in imports and "__import__" not in calls
        elif "forbid_call" in c:
            ok = c["forbid_call"] not in calls and not (c["forbid_call"] == "float" and floats)
        elif "forbid_div" in c:
            ok = not divs
        if ok is not None:
            out[c["req"]] = out.get(c["req"], True) and ok
    return out


_RUNNER = r'''
import json, sys
src, cases = json.load(sys.stdin)
ns = {}
res = []
try:
    exec(compile(src, "<answer>", "exec"), ns)
except Exception as e:
    print(json.dumps([[False, "does not run: %s" % type(e).__name__] for _ in cases])); sys.exit()
for call, expect, raises in cases:
    try:
        got = eval(call, ns)
        if raises:
            res.append([False, "returned %r" % (got,)])
        else:
            res.append([json.loads(json.dumps(got)) == expect, "got %r" % (got,)])
    except Exception as e:
        res.append([bool(raises) and type(e).__name__ == raises, "raised %s" % type(e).__name__])
print(json.dumps(res))
'''


def _run_code(code: str, cases: list[tuple[str, Any, Optional[str]]], timeout: float = 10.0) -> list[tuple[bool, str]]:
    with tempfile.TemporaryDirectory() as d:
        r = Path(d) / "run.py"
        r.write_text(_RUNNER)
        try:
            p = subprocess.run([sys.executable, "-I", str(r)], input=json.dumps([code, cases]), capture_output=True,
                               text=True, timeout=timeout, cwd=d)
            return [tuple(x) for x in json.loads(p.stdout.strip().splitlines()[-1])]
        except (subprocess.TimeoutExpired, json.JSONDecodeError, IndexError):
            return [(False, "timed out or crashed")] * len(cases)


def _num(v: Any) -> float:
    if isinstance(v, (int, float)):
        return float(v)
    m = re.search(r"-?\d[\d,]*\.?\d*", str(v))
    return float(m.group(0).replace(",", "")) if m else float("nan")


def _weekday(v: Any) -> int:
    try:
        return dt.date.fromisoformat(str(v)[:10]).weekday()
    except ValueError:
        return -1


def check(task: dict[str, Any], reply: str) -> dict[str, Any]:
    """Score one reply: per requirement pass or fail, and success when all pass."""
    reqs = {r["id"]: True for r in task["requirements"]}
    notes: dict[str, list[str]] = {}
    if task["kind"] == "code":
        code = extract_code(reply)
        for rid, ok in _static_checks(code, task["checks"]).items():
            reqs[rid] = reqs[rid] and ok
            if not ok:
                notes.setdefault(rid, []).append("uses something the user ruled out")
        calls = [c for c in task["checks"] if "call" in c]
        results = _run_code(code, [(c["call"], c.get("expect"), c.get("raises")) for c in calls])
        cases = [why for _, why in results]
        for c, (ok, why) in zip(calls, results):
            if not ok:
                reqs[c["req"]] = False
                notes.setdefault(c["req"], []).append(f"{c['call']}: {why}"[:160])
    else:
        p = extract_json(reply)
        for c in task["checks"]:
            try:
                ok = bool(p is not None and eval(c["rule"], {"__builtins__": {"str": str, "len": len}, "num": _num,
                                                              "weekday": _weekday, "p": p}))
            except Exception:  # noqa: BLE001 - a missing field or a wrong type fails the rule
                ok = False
            if not ok:
                reqs[c["req"]] = False
                notes.setdefault(c["req"], []).append("rule not met" if p is not None else "no JSON object")
    out = {"success": all(reqs.values()), "requirements": reqs, "notes": notes}
    if task["kind"] == "code":
        out["cases"] = cases  # what each hidden case returned, for agreement with A
    return out


def validate(pack: dict[str, Any]) -> list[str]:
    """The checker must pass the reference and catch every decoy on the requirement it targets; anchors must be
    in the chat and not in the filler."""
    problems = []
    pad = " ".join(u + " " + a for u, a in pack["padding"]).lower()
    for task in pack["tasks"]:
        ref = task["reference"] if task["kind"] == "plan" else f"```python\n{task['reference']}```"
        r = check(task, ref)
        if not r["success"]:
            problems.append(f"{task['id']}: reference fails {[k for k, v in r['requirements'].items() if not v]} {r['notes']}")
        for d in task["decoys"]:
            text = d["code"] if task["kind"] == "plan" else f"```python\n{d['code']}```"
            r = check(task, text)
            if r["requirements"].get(d["target"], True):
                problems.append(f"{task['id']}: decoy for {d['target']} passes it")
        chat = " ".join(t for _, t in task["turns"]).lower()
        for req in task["requirements"]:
            if not present(chat, req["anchors"]):
                problems.append(f"{task['id']}.{req['id']}: anchors not in the chat")
            if present(pad, req["anchors"]):
                problems.append(f"{task['id']}.{req['id']}: anchors also in the filler")
        ids = {r["id"] for r in task["requirements"]}
        if ids != {c["req"] for c in task["checks"]} or ids != {d["target"] for d in task["decoys"]}:
            problems.append(f"{task['id']}: every requirement needs a check and a decoy")
    return problems


# --------------------------------------------------------------------------------------------- conditions

def _events(turns: list[Turn]):
    from pcst.events import parse_transcript

    return parse_transcript([{"role": t.role, "content": t.text} for t in turns])


def pcst_handover(turns: list[Turn], state_only: bool = False, target: str = "local", style: str = "sections") -> str:
    from pcst.extract.rules import RuleExtractor
    from pcst.governance import govern
    from pcst.transfer import TransferRequest, transfer

    ev = _events(turns)
    doc = govern(RuleExtractor().extract(ev, session_id="outcome"))
    res = transfer(doc, TransferRequest(target=target, safety_net=not state_only, style=style), events=ev)
    return res.payload.text if res.payload else ""


def recent(turns: list[Turn], budget: int = RECENT_BUDGET) -> str:
    from .methods import RECENT_HEADER, _fit_tail

    return RECENT_HEADER + render(_fit_tail(turns, _tok(RECENT_HEADER), budget))


def inputs(turns: list[Turn], ask: str, summary: Optional[str] = None) -> dict[str, Any]:
    """What each condition's model reads, as (system, messages). B-summary needs A's summary (a model call)."""
    msgs = [{"role": t.role, "content": t.text} for t in turns] + [{"role": "user", "content": ask}]
    out: dict[str, Any] = {
        "A-continue": msgs,
        "B-full": msgs,
        "B-recent": [{"role": "user", "content": HANDOVER_FRAME.format(handover=recent(turns), ask=ask)}],
        "B-pcst": [{"role": "user", "content": HANDOVER_FRAME.format(handover=pcst_handover(turns), ask=ask)}],
        "B-pcst-state": [{"role": "user", "content": HANDOVER_FRAME.format(handover=pcst_handover(turns, True), ask=ask)}],
    }
    if summary is not None:
        out["B-summary"] = [{"role": "user", "content": HANDOVER_FRAME.format(handover=summary, ask=ask)}]
    return out


def _text(msgs: list[dict]) -> str:
    return "\n".join(m["content"] for m in msgs)


def coverage(task: dict[str, Any], msgs: list[dict]) -> dict[str, bool]:
    text = _text(msgs).lower()
    return {r["id"]: present(text, r["anchors"]) for r in task["requirements"]}


# --------------------------------------------------------------------------------------------- cost

# USD per million tokens. Claude prices from Anthropic's published price list as cached on 10 Dec 2026; cache reads
# and 5-minute cache writes (1.25x input) from Anthropic's prompt-caching docs. A local model costs nothing to call.
PRICES: dict[str, dict[str, float]] = {
    "claude-opus-5-6": {"in": 4.00, "out": 20.00, "cache_read": 0.20, "cache_write": 5.00},
    "claude-sonnet-5-6": {"in": 2.00, "out": 10.00, "cache_read": 0.10, "cache_write": 2.50},
    "claude-haiku-5-5": {"in": 0.10, "out": 0.50, "cache_read": 0.01, "cache_write": 0.125},
    "local": {"in": 0.0, "out": 0.0, "cache_read": 0.0, "cache_write": 0.0},
}
PRICE_SOURCE = "Anthropic price list cached 2026-12-10 (claude-api reference); cache read/write ratios from its prompt-caching page"


def cost(model: str, inp: int, out: int, cached: int = 0, write: int = 0) -> float:
    p = PRICES[model]
    return ((inp - cached - write) * p["in"] + cached * p["cache_read"] + write * p["cache_write"] + out * p["out"]) / 1e6


def cost_table(chat_tokens: int, handover_tokens: int, ask_tokens: int, out_tokens: int, model: str,
               extractor_model: Optional[str] = None, state_tokens: int = 0, k: int = 5) -> dict[str, float]:
    """A continues on the whole chat vs B on a handover, for one final ask and for k more exchanges."""
    a_in = chat_tokens + ask_tokens
    b_in = handover_tokens + ask_tokens
    extract = cost(extractor_model, chat_tokens, state_tokens) if extractor_model else 0.0
    turn = ask_tokens + out_tokens  # each later exchange adds about this much history
    def more(base: int) -> float:  # noqa: E306 - k more exchanges, history cached, new turn written
        return sum(cost(model, base + i * turn + ask_tokens, out_tokens, cached=base + i * turn, write=ask_tokens)
                   for i in range(1, k + 1))
    return {
        "A_warm": cost(model, a_in, out_tokens, cached=chat_tokens),
        "A_cold": cost(model, a_in, out_tokens),
        "A_cold_cache_on": cost(model, a_in, out_tokens, write=chat_tokens),
        "B": cost(model, b_in, out_tokens) + extract,
        "B_extraction": extract,
        f"A_warm_plus_{k}": cost(model, a_in, out_tokens, cached=chat_tokens) + more(a_in + out_tokens),
        f"B_plus_{k}": cost(model, b_in, out_tokens) + extract + more(b_in + out_tokens),
    }


# --------------------------------------------------------------------------------------------- running

def run_static(pack_path: str | Path, out_dir: str | Path) -> dict[str, Any]:
    """The model-free part: checker validation, requirement coverage per condition, tokens and cost."""
    pack = load_pack(pack_path)
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    problems = validate(pack)
    rows = []
    for task, turns, info in scenarios(pack):
        ask = task["final_ask"]
        ins = inputs(turns, ask)
        ref = task["reference"] if task["kind"] == "plan" else f"```python\n{task['reference']}```"
        out_tok = _tok(ref)
        row = {**info, "conditions": {}}
        state = pcst_handover(turns, True)
        for cond, msgs in ins.items():
            row["conditions"][cond] = {"tokens": _tok(_text(msgs)), "coverage": coverage(task, msgs)}
        hand = row["conditions"]["B-pcst"]["tokens"] - _tok(ask)
        row["cost"] = {m: cost_table(info["chat_tokens"], hand, _tok(ask), out_tok, m) for m in PRICES if m != "local"}
        row["cost_llm_extraction"] = {m: cost_table(info["chat_tokens"], hand, _tok(ask), out_tok, m, extractor_model=m,
                                                    state_tokens=_tok(state)) for m in PRICES if m != "local"}
        row["output_tokens_estimate"] = out_tok
        rows.append(row)
    with (out / "static_rows.jsonl").open("w") as f:
        for r in rows:
            f.write(json.dumps(r) + "\n")
    summ: dict[str, Any] = {"meta": {"outcome_version": OUTCOME_VERSION, "pack": str(pack_path), "price_source": PRICE_SOURCE,
                                     "checker_problems": problems, "tasks": len(pack["tasks"]), "chats": len(rows),
                                     "token_counts": "PCST estimator, about 4 characters per token"}}
    conds = list(rows[0]["conditions"]) if rows else []
    for cond in conds:
        cov = [v for r in rows for v in r["conditions"][cond]["coverage"].values()]
        by_kind: dict[str, list[bool]] = {}
        for task in pack["tasks"]:
            kinds = {r["id"]: r["kind"] for r in task["requirements"]}
            for r in rows:
                if r["task"] == task["id"]:
                    for rid, v in r["conditions"][cond]["coverage"].items():
                        by_kind.setdefault(kinds[rid], []).append(v)
        summ[cond] = {
            "coverage": sum(cov) / len(cov),
            "coverage_by_kind": {k: sum(v) / len(v) for k, v in sorted(by_kind.items())},
            "tokens_by_length": {L: round(sum(r["conditions"][cond]["tokens"] for r in rows if r["length"] == L)
                                          / max(1, sum(1 for r in rows if r["length"] == L))) for L in LENGTHS},
        }
    for L in LENGTHS:
        rs = [r for r in rows if r["length"] == L]
        summ.setdefault("cost", {})[L] = {m: {k: round(sum(r["cost"][m][k] for r in rs) / len(rs), 5) for k in rs[0]["cost"][m]}
                                          for m in rs[0]["cost"]}
        summ.setdefault("cost_llm_extraction", {})[L] = {
            m: {k: round(sum(r["cost_llm_extraction"][m][k] for r in rs) / len(rs), 5) for k in ("B", "B_extraction")}
            for m in rs[0]["cost_llm_extraction"]}
    (out / "static_summary.json").write_text(json.dumps(summ, indent=1))
    return summ


def _sidecar_status() -> Optional[dict]:
    import urllib.request

    base = os.environ.get("SIDECAR_URL", "http://127.0.0.1:8788").rstrip("/")
    req = urllib.request.Request(f"{base}/sidecar/status", headers={"x-api-key": os.environ.get("SIDECAR_TOKEN", "")})
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return json.loads(r.read().decode())
    except Exception as e:  # noqa: BLE001 - recorded, not fatal
        return {"error": str(e)[:200]}


def _pcst_commit() -> Optional[str]:
    try:
        return subprocess.run(["git", "rev-parse", "--short", "HEAD"], capture_output=True, text=True, timeout=10,
                              cwd=Path(__file__).resolve().parent).stdout.strip() or None
    except Exception:  # noqa: BLE001
        return None


def summarize(rows: list[dict], pack: dict[str, Any]) -> dict[str, Any]:
    """Success and requirement rates with Wilson intervals, by kind, agreement with A, paired differences, cost."""
    from .stats import bootstrap_diff, wilson

    kinds = {(t["id"], r["id"]): r["kind"] for t in pack["tasks"] for r in t["requirements"]}
    out: dict[str, Any] = {}
    for cond in CONDITIONS:
        vs = [(r, r["results"][cond]) for r in rows if cond in r["results"]]
        ok = [(r, v) for r, v in vs if v.get("status") == "ok"]
        if not vs:
            continue
        succ = sum(bool(v["success"]) for _, v in ok)
        req_k = sum(sum(v["requirements"].values()) for _, v in ok)
        req_n = sum(len(v["requirements"]) for _, v in ok)
        by_kind: dict[str, list[int]] = {}
        for r, v in ok:
            for rid, passed in v["requirements"].items():
                k = kinds.get((r["task"], rid), "other")
                by_kind.setdefault(k, [0, 0])
                by_kind[k][0] += int(passed)
                by_kind[k][1] += 1
        a_ok = [(r, v) for r, v in ok if r["results"].get("A-continue", {}).get("success")]
        same_cases = [(sum(x == y for x, y in zip(v["cases"], r["results"]["A-continue"]["cases"])), len(v["cases"]))
                      for r, v in ok if v.get("cases") and r["results"].get("A-continue", {}).get("cases")]
        served = sorted({f"{(v.get('meta') or {}).get('adapter')}:{(v.get('meta') or {}).get('served_model')}" for _, v in ok})
        out[cond] = {
            "n": len(ok), "errors": len(vs) - len(ok),
            "success": wilson(succ, len(ok)), "requirements": wilson(req_k, req_n),
            "requirements_by_kind": {k: wilson(a, b) for k, (a, b) in sorted(by_kind.items())},
            "succeeds_when_A_succeeds": wilson(sum(bool(v["success"]) for _, v in a_ok), len(a_ok)) if cond != "A-continue" else None,
            "same_case_outputs_as_A": (sum(a for a, _ in same_cases) / sum(b for _, b in same_cases)) if same_cases and cond != "A-continue" else None,
            "input_tokens_avg": round(sum(v.get("input_tokens", 0) for _, v in ok) / max(1, len(ok))),
            "output_tokens_avg": round(sum(v.get("output_tokens", 0) for _, v in ok) / max(1, len(ok))),
            "seconds_avg": round(sum((v.get("meta") or {}).get("seconds") or 0 for _, v in ok) / max(1, len(ok)), 1),
            "served_by": served,
        }

    def scores(cond: str) -> dict[str, dict[str, float]]:
        d: dict[str, dict[str, float]] = {}
        for r in rows:
            v = r["results"].get(cond)
            if v and v.get("status") == "ok":
                d.setdefault(r["task"], {})[f"{r['length']}-s{r['seed']}"] = float(bool(v["success"]))
        return d

    pairs = [("B-pcst", "A-continue"), ("B-pcst", "B-full"), ("B-pcst", "B-summary"), ("B-pcst", "B-recent"),
             ("B-pcst-state", "B-pcst"), ("B-full", "A-continue")]
    out["differences_in_success"] = {f"{a} minus {b}": bootstrap_diff(scores(a), scores(b)) for a, b in pairs}

    # cost at API list prices, from measured output lengths (the plans themselves charge nothing per call)
    long_rows = [r for r in rows if r["length"] == "long" and r["results"].get("A-continue", {}).get("status") == "ok"
                 and r["results"].get("B-pcst", {}).get("status") == "ok"]
    if long_rows:
        cost_avg: dict[str, dict[str, float]] = {}
        for model in ("claude-opus-5-6", "claude-sonnet-5-6", "claude-haiku-5-5"):
            tabs = []
            for r in long_rows:
                A, Bp = r["results"]["A-continue"], r["results"]["B-pcst"]
                ask = _tok(r["final_ask"])
                t = cost_table(A["input_tokens"] - ask, Bp["input_tokens"] - ask, ask, Bp["output_tokens"], model)
                t["A_warm"] = cost(model, A["input_tokens"], A["output_tokens"], cached=A["input_tokens"] - ask)
                t["A_cold"] = cost(model, A["input_tokens"], A["output_tokens"])
                tabs.append(t)
            cost_avg[model] = {k: round(sum(t[k] for t in tabs) / len(tabs), 5) for k in tabs[0]}
        out["cost_long_chats_usd"] = {"note": "API list prices for the same tokens; output lengths measured from the replies. "
                                              "Through a subscription CLI each call costs plan usage, not dollars.",
                                      "price_source": PRICE_SOURCE, "n": len(long_rows), **cost_avg}
    return out


def run_models(pack_path: str | Path, out_dir: str | Path, model_a: str, model_b: str, cache_dir: Optional[str] = None,
               log=print, lengths: Optional[list[str]] = None) -> dict[str, Any]:
    """The scored run: needs two real models, e.g. sidecar:claude-code/sonnet and sidecar:codex/default.

    Every call is kept on disk under the run directory, so a run that stops (a plan's usage limit, a closed laptop)
    continues where it stopped when the same command is run again.
    """
    import hashlib

    from .models import Client, UsageLimit, parse_model

    A, B = parse_model(model_a), parse_model(model_b)
    if A.is_mock or B.is_mock:
        raise SystemExit("the outcome track reports no mock numbers: give two real models")
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    client = Client(cache_dir or out / "calls")
    pack = load_pack(pack_path)
    meta: dict[str, Any] = {
        "model_a": A.id, "model_b": B.id, "family_a": A.family, "family_b": B.family, "pack": Path(pack_path).name,
        "pack_sha256": hashlib.sha256(Path(pack_path).read_bytes()).hexdigest(), "protocol": f"outcome v{OUTCOME_VERSION}",
        "pcst_commit": _pcst_commit(), "started": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "token_counts": "PCST's estimator (about four characters per token) for inputs and outputs",
        "lengths": lengths or list(LENGTHS),
    }
    if "sidecar" in (A.provider, B.provider):
        meta["sidecar_status"] = _sidecar_status()
    rows: list[dict] = []
    stopped = None
    try:
        for task, turns, info in scenarios(pack):
            if lengths and info["length"] not in lengths:
                continue
            ask = task["final_ask"]
            summ = client.chat(A, "", [{"role": t.role, "content": t.text} for t in turns] + [{"role": "user", "content": SUMMARY_PROMPT}],
                               max_tokens=4000)
            ins = inputs(turns, ask, summ.text if summ.status == "ok" else None)
            res: dict[str, Any] = {}
            for cond, msgs in ins.items():
                m = A if cond.startswith("A-") else B
                r = client.chat(m, SYSTEM, msgs, max_tokens=4000)
                res[cond] = {"status": r.status, "error": r.error, **(check(task, r.text) if r.status == "ok" else {}),
                             "input_tokens": _tok(SYSTEM + _text(msgs)), "output_tokens": _tok(r.text),
                             "meta": r.meta, "reply": r.text}
            if summ.status != "ok":
                res["B-summary"] = {"status": "error", "error": f"A's summary failed: {summ.error}"}
            res["B-summary-note"] = {"summary_meta": summ.meta, "summary_tokens": _tok(summ.text)}
            a_ok = res.get("A-continue", {}).get("success")
            for cond, v in res.items():
                if "status" in v:
                    v["agrees_with_A"] = (v.get("success") == a_ok) if a_ok is not None and v.get("status") == "ok" else None
            rows.append({**info, "final_ask": ask, "model_a": A.id, "model_b": B.id, "results": res})
            log(f"{info['task']} {info['length']} s{info['seed']}: " + ", ".join(
                f"{c} {'ok' if v.get('success') else ('error' if v.get('status') == 'error' else 'x')}"
                for c, v in res.items() if "status" in v))
    except UsageLimit as e:
        stopped = str(e)
        log(f"stopped: {stopped}\nrun the same command again after the limit resets; finished calls are kept.")
    with (out / "rows.jsonl").open("w") as f:
        for r in rows:
            f.write(json.dumps(r) + "\n")
    meta.update({"finished": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "scenarios_done": len(rows),
                 "scenarios_total": sum(1 for _, _, i in scenarios(pack) if not lengths or i["length"] in lengths),
                 "stopped": stopped})
    summary = {"meta": meta, **summarize(rows, pack)}
    (out / "summary.json").write_text(json.dumps(summary, indent=1))
    (out / "REPORT.md").write_text(report(summary))
    return summary


def _pct(w) -> str:
    if not w or w[0] is None:
        return "n/a"
    return f"{w[0]:.0%} ({w[1]:.0%} to {w[2]:.0%})"


def report(summary: dict[str, Any]) -> str:
    """A short markdown report of one scored run."""
    m = summary["meta"]
    lines = [f"# Outcome track: {m['model_a']} continues vs {m['model_b']} takes over", "",
             f"Pack `{m['pack']}` (sha256 {m['pack_sha256'][:12]}), protocol {m['protocol']}, PCST {m.get('pcst_commit')}, "
             f"{m['scenarios_done']} of {m['scenarios_total']} scenarios ({', '.join(m.get('lengths', []))} chats), "
             f"{m['started']} to {m['finished']}.", ""]
    if m.get("stopped"):
        lines += [f"**Stopped early:** {m['stopped']}. Run the same command again to finish.", ""]
    lines += ["Success is passing every hidden test or rule; brackets are Wilson 95% intervals. With this few tasks a "
              "difference under about 20 points is noise.", "",
              "| Condition | Success | Requirements met | Succeeds when A does | Input tokens | Errors | Answered by |",
              "|---|---|---|---|---|---|---|"]
    for c in CONDITIONS:
        v = summary.get(c)
        if v:
            lines.append(f"| {c} | {_pct(v['success'])} | {_pct(v['requirements'])} | {_pct(v['succeeds_when_A_succeeds'])} | "
                         f"{v['input_tokens_avg']} | {v['errors']} | {', '.join(v['served_by'])} |")
    lines += ["", "| Difference in success (paired bootstrap) | Point | 95% interval |", "|---|---|---|"]
    for k, (pt, lo, hi) in summary.get("differences_in_success", {}).items():
        if pt is not None:
            lines.append(f"| {k} | {pt:+.0%} | {lo:+.0%} to {hi:+.0%} |")
    kinds = sorted({k for c in CONDITIONS if summary.get(c) for k in summary[c]["requirements_by_kind"]})
    if kinds:
        lines += ["", "| Requirement kind | " + " | ".join(c for c in CONDITIONS if summary.get(c)) + " |",
                  "|---|" + "---|" * sum(1 for c in CONDITIONS if summary.get(c))]
        for k in kinds:
            lines.append(f"| {k} | " + " | ".join(
                (lambda w: f"{w[0]:.0%}" if w and w[0] is not None else "n/a")(summary[c]["requirements_by_kind"].get(k))
                for c in CONDITIONS if summary.get(c)) + " |")
    cst = summary.get("cost_long_chats_usd")
    if cst:
        lines += ["", f"Cost on long chats at API list prices ({cst['n']} scenarios; {cst['note']})", "",
                  "| Price row | A warm | A cold | B on PCST | A warm + 5 turns | B + 5 turns |", "|---|---|---|---|---|---|"]
        for model in ("claude-opus-5-6", "claude-sonnet-5-6", "claude-haiku-5-5"):
            t = cst[model]
            lines.append(f"| {model} | ${t['A_warm']:.4f} | ${t['A_cold']:.4f} | ${t['B']:.4f} | ${t['A_warm_plus_5']:.4f} | ${t['B_plus_5']:.4f} |")
    return "\n".join(lines) + "\n"
