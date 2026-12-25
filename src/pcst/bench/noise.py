"""Synthetic padding to simulate long sessions.

Real working sessions are long and full of digressions, so early hard constraints end up far from
the end of the context. `pad` inserts off-topic exchanges (seeded, deterministic) between the second
turn and the last two turns. Some digressions deliberately contain cue words ("must", "let's go
with", "not sure") so extractors and cue-based baselines also face false-positive pressure.

This is synthetic and labelled as such in every report.
"""

from __future__ import annotations

import random

from ..events import Event

DIGRESSIONS: list[tuple[str, str]] = [
    (
        "Random question, what's the difference between a process and a thread again?",
        "A process has its own memory space and resources; threads live inside a process and share its memory. "
        "That makes threads cheaper to create and switch between, but it also means they need synchronisation "
        "such as locks or queues to avoid race conditions. Processes are isolated, so a crash in one usually "
        "doesn't take down the others, which is why some servers use a pre-fork model.",
    ),
    (
        "Can you recommend a good book on distributed systems? I keep hearing about one with a pig on the cover.",
        "You're probably thinking of Designing Data-Intensive Applications by Martin Kleppmann, which has a boar "
        "on the cover. It covers replication, partitioning, transactions and stream processing with a practical "
        "angle. For something more formal, Distributed Systems by van Steen and Tanenbaum is a solid textbook.",
    ),
    (
        "Ugh my laptop fan is so loud today. Any quick fixes?",
        "Check what's using CPU first: Activity Monitor on macOS or Task Manager on Windows. Browser tabs with "
        "heavy pages, indexing jobs and Docker containers are common culprits. Cleaning dust from the vents and "
        "using the machine on a hard surface also helps airflow. If it's an older laptop, re-applying thermal "
        "paste can make a big difference, but that requires opening it up.",
    ),
    (
        "What's a good way to remember the difference between precision and recall?",
        "Precision asks: of everything I flagged, how much was right? Recall asks: of everything that was really "
        "there, how much did I find? A spam filter that flags only one email, correctly, has perfect precision and "
        "terrible recall. People often summarise the tradeoff with the F1 score, the harmonic mean of the two.",
    ),
    (
        "My friend says I must try the new ramen place near the station. Have you heard anything about ramen trends?",
        "Lately a lot of shops lean into lighter chicken-based paitan broths and creative toppings, alongside the "
        "classic tonkotsu. If it's a popular new place, going right at opening time usually avoids the queue. "
        "I can't check that specific restaurant, but reviews from the last month are usually the best guide.",
    ),
    (
        "Is it worth learning Rust this year? Not sure I have the time.",
        "It depends on what you build. Rust shines for systems work, CLIs, performance-sensitive services and "
        "WebAssembly, and its ownership model teaches habits that carry over to other languages. The learning "
        "curve is real, mostly around the borrow checker. A small side project, like rewriting a script you "
        "already use, is a low-cost way to find out if you like it.",
    ),
    (
        "How do I make git forget a file I accidentally committed but keep it locally?",
        "Run git rm --cached path/to/file, add the path to .gitignore, and commit. The file stays on disk but "
        "git stops tracking it. If it contained a secret, removing it from history needs git filter-repo or BFG, "
        "and you should rotate the secret anyway, since anyone who cloned already has it.",
    ),
    (
        "Let's go with a quick tangent: what's the deal with the Monty Hall problem?",
        "You pick one of three doors; the host, who knows where the car is, opens another door with a goat. "
        "Switching wins two thirds of the time, because your first pick was right only one third of the time and "
        "the host's choice gives you information. It feels wrong to most people, which is why it's famous.",
    ),
    (
        "What should I eat before a long run? I always forget to plan this.",
        "Something easy to digest with carbohydrates, eaten one to three hours before: toast with banana, oats, "
        "or rice. Avoid a lot of fat or fibre right before. For runs over about 90 minutes, people often take "
        "gels or a sports drink along the way. Practise on training runs rather than trying something new on race day.",
    ),
    (
        "Quick one: tabs or spaces?",
        "Spaces are the default in most style guides, like PEP 8 for Python, and they render the same everywhere. "
        "Tabs let each reader pick their indent width. The honest answer is: whatever the project already uses, "
        "enforced by a formatter so nobody has to think about it.",
    ),
    (
        "Do you know why the sky is blue?",
        "Sunlight scatters off molecules in the atmosphere, and shorter wavelengths scatter much more strongly, "
        "an effect called Rayleigh scattering. Blue light is scattered across the sky, so it reaches your eyes "
        "from every direction. At sunset the light passes through more air, the blue is scattered away, and the "
        "reds and oranges are what's left.",
    ),
    (
        "I need to remember to call my bank about a card fee, totally unrelated to this. Anyway, what's a good "
        "keyboard shortcut cheat sheet for VS Code?",
        "The official one is in the Help menu under Keyboard Shortcuts Reference. The ones worth learning first: "
        "Ctrl/Cmd+P to open files, Ctrl/Cmd+Shift+P for the command palette, Alt/Option+Up/Down to move lines, "
        "and Ctrl/Cmd+D to select the next occurrence for multi-cursor edits.",
    ),
]


def pad(events: list[Event], exchanges: int, seed: int = 7) -> list[Event]:
    """Insert `exchanges` digression pairs. Event ids are re-numbered; original ids are kept in meta."""
    if exchanges <= 0:
        return list(events)
    rng = random.Random(seed)
    pool = list(DIGRESSIONS)
    rng.shuffle(pool)
    chosen = [pool[i % len(pool)] for i in range(exchanges)]
    lo, hi = min(2, len(events)), max(min(2, len(events)), len(events) - 2)
    slots = sorted(rng.randint(lo, hi) for _ in chosen)
    out: list[Event] = []
    j = 0
    for i, e in enumerate(events):
        while j < len(slots) and slots[j] == i:
            q, a = chosen[j]
            out.append(Event(event_id="", index=0, role="user", content=q, meta={"noise": True}))
            out.append(Event(event_id="", index=0, role="assistant", content=a, meta={"noise": True}))
            j += 1
        out.append(e)
    while j < len(slots):
        q, a = chosen[j]
        out.extend(
            [
                Event(event_id="", index=0, role="user", content=q, meta={"noise": True}),
                Event(event_id="", index=0, role="assistant", content=a, meta={"noise": True}),
            ]
        )
        j += 1
    return [
        e.model_copy(update={"event_id": f"e{i}", "index": i, "meta": {**e.meta, "orig_id": e.event_id or None}})
        for i, e in enumerate(out)
    ]
