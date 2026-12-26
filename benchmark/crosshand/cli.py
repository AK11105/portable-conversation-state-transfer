"""crosshand: generate | validate | seal | verify | run | report | scale | agree | outcome | diary"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Optional

PACKS = Path(__file__).parent / "packs"


def _budgets(s: str) -> list[Optional[int]]:
    return [None if b.strip() in ("full", "none") else int(b) for b in s.split(",")]


def main(argv: Optional[list[str]] = None) -> int:
    ap = argparse.ArgumentParser(prog="crosshand", description="Benchmark for handing a task from one model to another.")
    sub = ap.add_subparsers(dest="cmd", required=True)

    g = sub.add_parser("generate", help="build a split from a pack")
    g.add_argument("--pack", default=str(PACKS / "dev.yaml"))
    g.add_argument("--split", default="dev")
    g.add_argument("--salt", default="", help="for held-out packs; keep it private until the reveal")
    g.add_argument("--out", required=True)

    v = sub.add_parser("validate", help="authoring checks on a pack")
    v.add_argument("--pack", default=str(PACKS / "dev.yaml"))
    v.add_argument("--salt", default="")

    s = sub.add_parser("seal", help="write SEAL.json for a private pack (commit step)")
    s.add_argument("--pack", required=True)
    s.add_argument("--salt", required=True)
    s.add_argument("--split", default="test-v1")
    s.add_argument("--out", required=True)
    s.add_argument("--frozen-commit", default=None)
    s.add_argument("--note", default=None)

    vf = sub.add_parser("verify", help="check a revealed pack and salt against SEAL.json (reveal step)")
    vf.add_argument("--seal", required=True)
    vf.add_argument("--pack", required=True)
    vf.add_argument("--salt", required=True)

    r = sub.add_parser("run", help="run methods on a split and write REPORT.md")
    r.add_argument("--split", required=True, help="directory of scenario JSON files")
    r.add_argument("--out", required=True)
    r.add_argument("--source", default="mock:a", help="provider:model the chat came from, e.g. anthropic:claude-haiku-5-5")
    r.add_argument("--target", default="mock:b", help="provider:model that continues, e.g. local:qwen2.5:7b-instruct")
    r.add_argument("--judge", default="mock:c", help="provider:model from a third family, or 'none'")
    r.add_argument("--source-family"), r.add_argument("--target-family"), r.add_argument("--judge-family")
    r.add_argument("--methods", default=None, help="comma-separated; default all")
    r.add_argument("--budgets", default="512,1024,2048")
    r.add_argument("--cache", default=".crosshand-cache")
    r.add_argument("--repeat", type=int, default=0, help="repeat index; each repeat has its own cache")
    r.add_argument("--limit", type=int, default=None)

    rp = sub.add_parser("report", help="rewrite REPORT.md from a finished run")
    rp.add_argument("--run", required=True)

    sc = sub.add_parser("scale", help="model-free checks on chats of growing length and complexity")
    sc.add_argument("--out", help="run directory; leave out to only validate the scaling pack")
    sc.add_argument("--pack", default=str(PACKS / "scale.yaml"))
    sc.add_argument("--lengths", default=None, help="comma-separated target lengths in tokens, default 500..128000")
    sc.add_argument("--seeds", default=None, help="comma-separated seeds, default 0,1")
    sc.add_argument("--charts", default=None, help="also write SVG charts here (needs matplotlib)")

    ag = sub.add_parser("agree", help="agreement track: does a handover say what the user agreed to? (model-free)")
    ag.add_argument("--out", help="run directory; leave out to only validate the pack")
    ag.add_argument("--pack", default=str(PACKS / "agree-dev-v1.yaml"))
    ag.add_argument("--methods", default=None, help="comma-separated, default all")

    oc = sub.add_parser("outcome", help="outcome track: model A continues vs model B on a handover, checked by tests")
    oc.add_argument("--pack", default=str(PACKS / "outcome-dev-v1.yaml"))
    oc.add_argument("--out", help="run directory; leave out to only validate the checkers")
    oc.add_argument("--model-a", help="e.g. local:qwen3:8b or anthropic:claude-sonnet-5-6; leave out for the model-free part")
    oc.add_argument("--model-b")
    oc.add_argument("--cache", default=None)
    oc.add_argument("--lengths", default=None, help="comma-separated subset of short,long (default both)")

    d = sub.add_parser("diary", help="daily-use log of model switches")
    dsub = d.add_subparsers(dest="dcmd", required=True)
    da = dsub.add_parser("add")
    da.add_argument("--source", required=True), da.add_argument("--target", required=True)
    da.add_argument("--method", required=True), da.add_argument("--corrections", type=int, required=True)
    da.add_argument("--note", default="")
    dsub.add_parser("report")

    a = ap.parse_args(argv)
    if a.cmd == "generate":
        from .generate import generate, validate, write_split

        ss = generate(a.pack, a.split, a.salt)
        probs = [p for x in ss for p in validate(x)]
        if probs:
            print("\n".join(probs), file=sys.stderr)
            return 1
        write_split(ss, a.out)
        print(f"wrote {len(ss)} scenarios ({sum(len(x.probes) for x in ss)} probes) to {a.out}")
    elif a.cmd == "validate":
        from .generate import generate, validate

        probs = [p for x in generate(a.pack, "check", a.salt) for p in validate(x)]
        print("\n".join(probs) or "ok")
        return 1 if probs else 0
    elif a.cmd == "seal":
        from .seal import seal

        rec = seal(a.pack, a.salt, a.split, a.out, a.note, a.frozen_commit)
        print(f"sealed {rec['n_scenarios']} scenarios, pack {rec['pack_sha256'][:12]}, salt {rec['salt_sha256'][:12]}")
    elif a.cmd == "verify":
        from .seal import verify

        probs = verify(a.seal, a.pack, a.salt)
        print("\n".join(probs) or "verified: pack, salt and every scenario match the seal")
        return 1 if probs else 0
    elif a.cmd == "run":
        from .report import write_report
        from .run import RunConfig, run

        cfg = RunConfig(split_dir=a.split, out_dir=a.out, source=a.source, target=a.target,
                        judge=None if a.judge == "none" else a.judge, budgets=_budgets(a.budgets),
                        cache_dir=a.cache, repeat=a.repeat, limit=a.limit, source_family=a.source_family,
                        target_family=a.target_family, judge_family=a.judge_family)
        if a.methods:
            cfg.methods = a.methods.split(",")
        res = run(cfg)
        print(Path(write_report(res, a.out)).read_text())
    elif a.cmd == "report":
        from .report import write_report
        from .run import load_run

        print(Path(write_report(load_run(a.run), a.run)).read_text())
    elif a.cmd == "scale":
        from . import scale

        probs = scale.validate(scale.load_pack(a.pack))
        if probs or not a.out:
            print("\n".join(probs) or "ok")
            return 1 if probs else 0
        ints = lambda v: [int(x) for x in v.split(",")] if v else None  # noqa: E731
        scale.run(a.out, lengths=ints(a.lengths), seeds=ints(a.seeds), pack_path=a.pack)
        if a.charts:
            from .scale_report import charts

            charts(a.out, a.charts)
        print(f"wrote {a.out}")
    elif a.cmd == "agree":
        from . import agree

        probs = agree.validate(agree.load_pack(a.pack))
        if probs or not a.out:
            print("\n".join(probs) or "ok")
            return 1 if probs else 0
        res = agree.run(a.pack, a.out, a.methods.split(",") if a.methods else None, log=lambda *x: None)
        for m, v in res.items():
            print(f"{m:22} carried {v['carried']:.0%}  right status {v['status_accuracy']:.0%}  "
                  f"false agreement {v['false_agreement']:.0%}  lost rejection {v['lost_rejection']:.0%}  {v['tokens']} tokens")
    elif a.cmd == "outcome":
        from . import outcome

        probs = outcome.validate(outcome.load_pack(a.pack))
        if probs or not a.out:
            print("\n".join(probs) or "ok: every checker passes its reference and catches its decoys")
            return 1 if probs else 0
        if a.model_a and a.model_b:
            res = outcome.run_models(a.pack, a.out, a.model_a, a.model_b, a.cache,
                                     lengths=a.lengths.split(",") if a.lengths else None)
            print(outcome.report(res))
            if res["meta"].get("stopped"):
                print(f"stopped early: {res['meta']['stopped']}\nrun the same command again to carry on")
                return 3
        else:
            res = outcome.run_static(a.pack, a.out)
            for cond, v in res.items():
                if cond not in ("meta", "cost", "cost_llm_extraction"):
                    print(f"{cond:14} requirements reaching the model {v['coverage']:.0%}  tokens {v['tokens_by_length']}")
        print(f"wrote {a.out}")
    elif a.cmd == "diary":
        from . import diary

        if a.dcmd == "add":
            print(diary.add(a.source, a.target, a.method, a.corrections, a.note))
        else:
            print(diary.report())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
