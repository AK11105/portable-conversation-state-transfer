"""Baselines the benchmark compares against. All are deterministic and need no model.

replay-window     most recent turns that fit the budget (what chat apps do when context runs out)
replay-headtail   first user turn + most recent turns (a common, stronger heuristic)
summary-tfidf     extractive summary: sentences ranked by TF-IDF centrality, kept in original order
summary-cued      extractive summary that favours sentences with decision/constraint/status cue words;
                  isolates "pick the right sentences" from "type and govern them", i.e. PCST minus structure

An LLM-written summary is the strongest summary baseline and needs a model: see
pcst.bench.behavior (condition "summary-llm").
"""

from __future__ import annotations

import math
import re
from collections import Counter
from typing import Optional

from .events import Event, estimate_tokens, render_transcript
from .extract.rules import (
    BLOCKED_CUES,
    DECISION_CUES,
    DONE_CUES,
    HARD_CUES,
    UNCERTAIN_CUES,
    content_words,
    sentences,
)

REPLAY_HEADER = "Here is the previous conversation, continue from where it left off.\n\n"
SUMMARY_HEADER = "Summary of the previous conversation, continue from where it left off.\n\n"


def replay_window(events: list[Event], budget: Optional[int]) -> str:
    if budget is None:
        return REPLAY_HEADER + render_transcript(events)
    kept: list[Event] = []
    used = estimate_tokens(REPLAY_HEADER)
    for e in reversed(events):
        t = estimate_tokens(render_transcript([e])) + 1
        if used + t > budget:
            break
        kept.append(e)
        used += t
    return REPLAY_HEADER + render_transcript(list(reversed(kept)))


def replay_headtail(events: list[Event], budget: Optional[int]) -> str:
    if budget is None:
        return REPLAY_HEADER + render_transcript(events)
    first_user = next((e for e in events if e.role == "user"), None)
    head = [first_user] if first_user else []
    used = estimate_tokens(REPLAY_HEADER) + (estimate_tokens(render_transcript(head)) if head else 0)
    if used > budget:
        return replay_window(events, budget)
    tail: list[Event] = []
    for e in reversed(events):
        if e is first_user:
            break
        t = estimate_tokens(render_transcript([e])) + 1
        if used + t > budget:
            break
        tail.append(e)
        used += t
    return REPLAY_HEADER + render_transcript(head + list(reversed(tail)))


def _all_sentences(events: list[Event]) -> list[tuple[int, str, str]]:
    out = []
    for e in events:
        if e.role == "tool":
            # keep only short result lines from tool output
            for line in e.content.splitlines():
                if 10 < len(line) < 200:
                    out.append((e.index, e.role, line.strip()))
            continue
        for s in sentences(e.content):
            out.append((e.index, e.role, s))
    return out


def _pack(ranked: list[tuple[float, int, str, str]], budget: Optional[int], header: str) -> str:
    chosen = []
    used = estimate_tokens(header)
    for score, pos, role, s in ranked:
        line = f"- ({role}) {s}"
        t = estimate_tokens(line)
        if budget is not None and used + t > budget:
            continue
        chosen.append((pos, line))
        used += t
    chosen.sort()
    return header + "\n".join(line for _, line in chosen)


def summary_tfidf(events: list[Event], budget: Optional[int]) -> str:
    sents = _all_sentences(events)
    docs = [content_words(s) for _, _, s in sents]
    df: Counter[str] = Counter(w for d in docs for w in d)
    n = max(1, len(docs))
    idf = {w: math.log(n / (1 + c)) + 1 for w, c in df.items()}
    centroid: Counter[str] = Counter()
    for d in docs:
        for w in d:
            centroid[w] += idf[w]
    ranked = []
    for pos, ((idx, role, s), d) in enumerate(zip(sents, docs)):
        if not d:
            continue
        score = sum(centroid[w] * idf[w] for w in d) / (len(d) ** 0.5)
        score *= 1.15 if role == "user" else 1.0
        ranked.append((score, pos, role, s))
    ranked.sort(key=lambda x: -x[0])
    return _pack(ranked, budget, SUMMARY_HEADER)


def summary_cued(events: list[Event], budget: Optional[int]) -> str:
    sents = _all_sentences(events)
    total = max(1, len(sents))
    ranked = []
    for pos, (idx, role, s) in enumerate(sents):
        score = 0.0
        if HARD_CUES.search(s):
            score += 3
        if DECISION_CUES.search(s):
            score += 2.5
        if UNCERTAIN_CUES.search(s) or BLOCKED_CUES.search(s):
            score += 2.5
        if DONE_CUES.search(s):
            score += 1.5
        if re.search(r"[\w\-]+\.(py|csv|pdf|docx|pptx|sql|yml|parquet|pt|tex)\b", s):
            score += 1
        score *= 1.3 if role in ("user", "system") else 1.0
        score += 0.5 * pos / total  # mild recency preference
        if score <= 0.6:
            continue
        ranked.append((-score, pos, role, s))
    ranked.sort()
    return _pack([(-a, b, c, d) for a, b, c, d in ranked], budget, SUMMARY_HEADER)


BASELINES = {
    "replay-window": replay_window,
    "replay-headtail": replay_headtail,
    "summary-tfidf": summary_tfidf,
    "summary-cued": summary_cued,
}
