"""Charts and tables for a scaling run: `python -m crosshand.scale_report RUN_DIR DOCS_ASSET_DIR`.

Needs matplotlib (pip install 'crosshand[charts]'). Charts are static SVG on a white card, with direct labels
and a legend, so they read the same in the docs' light and dark themes.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from statistics import mean

from . import scale as S

# validated categorical slots (light), in fixed order: blue, orange, aqua, yellow
BLUE, ORANGE, AQUA, YELLOW, MAGENTA, GRAY = "#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac", "#8a8a8a"
INK, INK2, GRID = "#191919", "#666666", "#e6e6e6"
SERIES = [  # (method, budget, label, colour, dashed)
    ("pcst-default", "none", "PCST default (no limit)", AQUA, False),
    ("pcst-rules", "none", "PCST state only, rules-v4", ORANGE, False),
    ("pcst-rules-v3", "none", "PCST state only, rules-v3", MAGENTA, True),
    ("truncate-recent", 32768, "Recent turns, 32k window", YELLOW, True),
    ("truncate-recent", 1024, "Recent turns, 1,024 tokens", BLUE, False),
]
LEN_LABEL = {500: "500", 2000: "2k", 8000: "8k", 32000: "32k", 128000: "128k"}


def _style(plt):
    plt.rcParams.update({
        "font.family": "DejaVu Sans", "font.size": 11, "axes.edgecolor": GRID, "axes.labelcolor": INK2,
        "xtick.color": INK2, "ytick.color": INK2, "axes.grid": True, "grid.color": GRID, "grid.linewidth": 0.8,
        "axes.spines.top": False, "axes.spines.right": False, "svg.fonttype": "none", "figure.facecolor": "white",
        "axes.facecolor": "white", "legend.frameon": False,
    })


def _line_chart(ax, xs, series_data, xlabels, ylabel):
    for label, colour, dashed, ys, lo, hi in series_data:
        ax.fill_between(xs, lo, hi, color=colour, alpha=0.12, linewidth=0)
        ax.plot(xs, ys, color=colour, linewidth=2, linestyle=(0, (4, 3)) if dashed else "-", marker="o", markersize=5,
                markeredgecolor="white", markeredgewidth=1.5, label=label)
    ax.set_xticks(xs, xlabels)
    ax.set_ylim(-3, 103)
    ax.set_yticks([0, 25, 50, 75, 100], ["0%", "25%", "50%", "75%", "100%"])
    ax.set_ylabel(ylabel)


def _end_labels(ax, xs, series_data):
    ends = sorted(((ys[-1], label) for label, _c, _d, ys, _l, _h in series_data), reverse=True)
    placed: list[float] = []
    for y, label in ends:
        yy = y
        while any(abs(yy - p) < 7 for p in placed):
            yy -= 7
        placed.append(yy)
        ax.annotate(label, (xs[-1], y), xytext=(10, (yy - y) * 2.2), textcoords="offset points", va="center",
                    fontsize=10, color=INK)


def charts(run_dir: str | Path, assets: str | Path, prefix: str = "scale-") -> dict:
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.pyplot as plt

    _style(plt)
    rows = S.load_rows(run_dir)
    assets = Path(assets)
    assets.mkdir(parents=True, exist_ok=True)
    out: dict = {}

    # 1. survival vs transcript length
    lengths = S.LENGTHS
    xs = list(range(len(lengths)))
    data = []
    for method, budget, label, colour, dashed in SERIES:
        t = S.table(rows, "target_length", method, budget)
        data.append((label, colour, dashed, [t[L][0] * 100 for L in lengths], [t[L][1] * 100 for L in lengths],
                     [t[L][2] * 100 for L in lengths]))
        out.setdefault("by_length", {})[f"{method}@{budget}"] = {L: t[L] for L in lengths}
    fig, ax = plt.subplots(figsize=(8.6, 4.4))
    _line_chart(ax, xs, data, [LEN_LABEL[L] for L in lengths], "Key facts in the handover")
    ax.set_xlabel("Transcript length (tokens)")
    _end_labels(ax, xs, data)
    ax.set_xlim(-0.2, len(xs) - 1 + 1.6)  # every line is named at its end, so no legend
    n = S.table(rows, "target_length", "pcst-default", "none")[lengths[0]][3]
    ax.set_title(f"{n} chats per point; band is a 95% interval", fontsize=10, color=INK2, loc="left")
    fig.tight_layout()
    fig.savefig(assets / f"{prefix}survival-by-length.svg", bbox_inches="tight")
    plt.close(fig)

    # 2. survival vs complexity at two lengths
    cx = sorted(S.COMPLEXITY)
    nfacts = {c: sum(v for k, v in S.COMPLEXITY[c].items() if k != "reversals") for c in cx}
    fig, axes = plt.subplots(1, 2, figsize=(9.2, 4.4), sharey=True)
    for ax, L in zip(axes, (2000, 32000)):
        data = []
        for method, budget, label, colour, dashed in SERIES:
            t = S.table(rows, "complexity", method, budget, target_length=L)
            data.append((label, colour, dashed, [t[c][0] * 100 for c in cx], [t[c][1] * 100 for c in cx],
                         [t[c][2] * 100 for c in cx]))
            out.setdefault("by_complexity", {}).setdefault(L, {})[f"{method}@{budget}"] = {c: t[c] for c in cx}
        _line_chart(ax, list(range(len(cx))), data, [f"{nfacts[c]}" for c in cx], "Key facts in the handover" if L == 2000 else "")
        ax.set_xlabel("Key facts in the chat")
        ax.set_title(f"{LEN_LABEL[L]}-token chats", fontsize=11, color=INK, loc="left")
    handles, labels = axes[0].get_legend_handles_labels()
    fig.legend(handles, labels, loc="lower center", ncol=4, fontsize=9, bbox_to_anchor=(0.5, -0.01))
    fig.tight_layout(rect=(0, 0.07, 1, 1))
    fig.savefig(assets / f"{prefix}survival-by-complexity.svg", bbox_inches="tight")
    plt.close(fig)

    # 3. handover size vs transcript size
    tok = {}
    for method, budget, label in (("full", "none", "Whole transcript"), ("pcst-default", "none", "PCST default"),
                                  ("pcst-rules", "none", "PCST state only"), ("key-oracle", "none", "Answer key")):
        tok[label] = [mean(r["handover_tokens"] for r in rows if r["method"] == method and r["budget"] == budget
                           and r["target_length"] == L) for L in lengths]
    out["tokens"] = tok
    fig, ax = plt.subplots(figsize=(8.6, 4.0))
    for (label, ys), colour in zip(tok.items(), (BLUE, AQUA, ORANGE, GRAY)):
        ax.plot(xs, ys, color=colour, linewidth=2, marker="o", markersize=5, markeredgecolor="white", markeredgewidth=1.5, label=label)
        ax.annotate(f"{label}: {ys[-1]:,.0f}", (xs[-1], ys[-1]), xytext=(10, 0), textcoords="offset points", va="center", fontsize=10, color=INK)
    uf = Path(run_dir) / "unfolded_tokens.json"
    if uf.exists():  # the filler repeats; this is what the default would cost if nothing repeated
        u = json.loads(uf.read_text())
        ys = [u[str(L)]["if_repeats_unfolded"] for L in lengths]
        out["tokens"]["PCST default if nothing repeated"] = ys
        ax.plot(xs, ys, color=AQUA, linewidth=2, linestyle=(0, (4, 3)), marker="o", markersize=5, markeredgecolor="white",
                markeredgewidth=1.5, label="PCST default if nothing repeated")
        ax.annotate(f"if nothing repeated: {ys[-1]:,.0f}", (xs[-1], ys[-1]), xytext=(10, 0), textcoords="offset points",
                    va="center", fontsize=10, color=INK)
    ax.set_yscale("log")
    ax.set_xticks(xs, [LEN_LABEL[L] for L in lengths])
    ax.set_xlabel("Transcript length (tokens)")
    ax.set_ylabel("Tokens handed over (log scale)")
    ax.set_xlim(-0.2, len(xs) - 1 + 2.0)
    ax.legend(loc="upper left", fontsize=9)
    fig.tight_layout()
    fig.savefig(assets / f"{prefix}handover-tokens.svg", bbox_inches="tight")
    plt.close(fig)

    # 4. what PCST rules keeps, by kind of fact, in the longest chats
    kinds = S.by_kind(rows, "pcst-rules", "none", target_length=128000)
    order = ["rule", "decision", "answer", "artifact", "blocker"]
    names = {"rule": "Rules", "decision": "Decisions", "answer": "Answers given", "artifact": "Facts in files", "blocker": "Blockers"}
    out["kinds_128k"] = kinds
    fig, ax = plt.subplots(figsize=(8.6, 3.1))
    for i, k in enumerate(order):
        kept, rev, n = kinds[k]
        missing = n - kept - rev
        left = 0.0
        for val, colour, lab in ((kept, AQUA, "Kept"), (rev, ORANGE, "Old version kept"), (missing, GRID, "Missing")):
            w = 100 * val / n
            if w:
                ax.barh(i, w - 0.4, left=left + 0.2, color=colour, height=0.6, label=lab if i == 0 or (lab == "Old version kept" and k == "decision") else None)
            left += w
        ax.annotate(f"{100 * kept / n:.0f}% kept", (101, i), va="center", fontsize=10, color=INK)
    ax.set_yticks(range(len(order)), [names[k] for k in order])
    ax.invert_yaxis()
    ax.set_xlim(0, 118)
    ax.set_xticks([0, 25, 50, 75, 100], ["0%", "25%", "50%", "75%", "100%"])
    ax.grid(axis="y", visible=False)
    ax.legend(loc="upper right", fontsize=9, ncol=3, bbox_to_anchor=(1.0, -0.12))
    ax.set_title("PCST state only (rules-v4) on 128k-token chats, by kind of fact", fontsize=10, color=INK2, loc="left")
    fig.tight_layout()
    fig.savefig(assets / f"{prefix}pcst-by-kind.svg", bbox_inches="tight")
    plt.close(fig)

    # tables that the docs quote
    out["depth_32k"] = {f"{m}@{b}": S.by_depth(rows, m, b, target_length=32000) for m, b, *_ in SERIES}
    out["budgets"] = {m: {L: {b: S.table(rows, "target_length", m, b, target_length=L)[L][0]
                                  for b in S.METHOD_BUDGETS[m] if b is not None} for L in lengths}
                      for m in ("truncate-recent", "pcst-rules+net", "pcst-rules+fill")}
    out["reversed"] = {m: {L: sum(r["reversed"] for r in rows if r["method"] == m and r["budget"] == b and r["target_length"] == L)
                           for L in lengths} for m, b in (("pcst-rules", "none"), ("pcst-rules-v3", "none"), ("pcst-default", "none"))}
    out["pcst_ms"] = {L: mean(r["ms"] for r in rows if r["method"] == "pcst-default" and r["target_length"] == L) for L in lengths}
    out["kinds_v3_128k"] = S.by_kind(rows, "pcst-rules-v3", "none", target_length=128000)
    (Path(run_dir) / "summary.json").write_text(json.dumps(out, indent=1, default=str))
    return out


if __name__ == "__main__":
    charts(sys.argv[1], sys.argv[2], *(sys.argv[3:4] or []))
