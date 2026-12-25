"""What PCST's default handover would cost if nothing in the chat repeated.

The scaling filler repeats past about 8,000 tokens, and the safety net carries an exact repeat once, so on these
chats the default looks cheaper than it would on a real chat. This counts every repeat at full size instead:
`python -m crosshand.scale_unfold PACK RUN_DIR` writes RUN_DIR/unfolded_tokens.json, which the token chart plots.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

from . import scale as S
from .methods import _pcst_events


def unfolded(pack_path: str | Path) -> dict:
    from pcst.compile import build_plan
    from pcst.extract.rules import RuleExtractor
    from pcst.governance import govern

    pk = S.load_pack(pack_path)
    res = {}
    for L in S.LENGTHS:
        folded, unfolded_, full = [], [], []
        for w in pk["worlds"]:
            for c in (1, 4):
                s, info = S.build(pk, w, c, L, 0)
                ev = _pcst_events(s)
                plan = build_plan(govern(RuleExtractor().extract(ev, session_id=s.id)), budget=None, residue_events=ev)
                r = plan.residue
                folded.append(plan.tokens)
                unfolded_.append(plan.tokens - r.tokens() + sum(x.tokens() * x.repeats for x in r.excerpts))
                full.append(info["transcript_tokens"])
        res[str(L)] = {"pcst_default_tokens": round(sum(folded) / len(folded)),
                       "if_repeats_unfolded": round(sum(unfolded_) / len(unfolded_)), "transcript": round(sum(full) / len(full))}
    return res


if __name__ == "__main__":
    out = unfolded(sys.argv[1])
    Path(sys.argv[2], "unfolded_tokens.json").write_text(json.dumps(out, indent=1))
    print(json.dumps(out, indent=1))
