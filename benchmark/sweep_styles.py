"""Usage: python benchmark/sweep_styles.py STYLES MODEL PACKS OUT.json [CACHE_DIR]

e.g. sections,brief sidecar:local/llama3.2:3b outcome-dev-v1,outcome-dev-v2 out.json. Short chats only.
"""
"""Tuning sweep on the tuned-on packs only: B on the whole chat vs B on PCST handovers in several styles, same model."""
import json, sys, time
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'benchmark'))
from crosshand import outcome
from crosshand.models import Client, parse_model
styles = sys.argv[1].split(',')
model = parse_model(sys.argv[2])
packs = sys.argv[3].split(',')
out = sys.argv[4]
client = Client(sys.argv[5] if len(sys.argv) > 5 else str(ROOT / 'benchmark/results/sweep-calls'))
rows = []
for pk in packs:
    pack = outcome.load_pack(ROOT / f'benchmark/crosshand/packs/{pk}.yaml')
    for task, turns, info in outcome.scenarios(pack):
        if info['length'] != 'short':
            continue
        ask = task['final_ask']
        msgs = {'B-full': [{"role": t.role, "content": t.text} for t in turns] + [{"role": "user", "content": ask}]}
        for st in styles:
            h = outcome.pcst_handover(turns, style=st)
            msgs['pcst-' + st] = [{"role": "user", "content": outcome.HANDOVER_FRAME.format(handover=h, ask=ask)}]
        res = {}
        for c, m in msgs.items():
            r = client.chat(model, outcome.SYSTEM, m, max_tokens=4000)
            res[c] = {'status': r.status, **(outcome.check(task, r.text) if r.status == 'ok' else {}),
                      'tokens': outcome._tok(outcome._text(m))}
        rows.append({'pack': pk, **info, 'res': res})
        print(pk, info['task'], info['seed'], {c: (v.get('success'), sum(v.get('requirements', {}).values())) for c, v in res.items()}, flush=True)
json.dump(rows, open(out, 'w'))
conds = ['B-full'] + ['pcst-' + s for s in styles]
for c in conds:
    ok = [r['res'][c] for r in rows if r['res'][c]['status'] == 'ok']
    succ = sum(v['success'] for v in ok); reqk = sum(sum(v['requirements'].values()) for v in ok); reqn = sum(len(v['requirements']) for v in ok)
    keep = [r for r in rows if r['res']['B-full'].get('success')]
    kept = sum(bool(r['res'][c].get('success')) for r in keep)
    print(f"{c:22} success {succ}/{len(ok)}  requirements {reqk}/{reqn} = {reqk/max(1,reqn):.0%}  kept full-chat successes {kept}/{len(keep)}  tokens {sum(v['tokens'] for v in ok)//max(1,len(ok))}")
