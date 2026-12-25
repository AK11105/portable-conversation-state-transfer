"""Commit-reveal for held-out packs.

`seal` writes SEAL.json with the SHA-256 of the private pack file, of the salt, and of every scenario the pack
generates with that salt. Commit SEAL.json, keep the pack and salt private, run the frozen methods, then publish
the pack and salt. Anyone can then run `verify` and check that the scenarios scored are the ones sealed before.
"""

from __future__ import annotations

import hashlib
import json
import time
from pathlib import Path
from typing import Any, Optional

from . import PROTOCOL_VERSION
from .generate import GENERATOR_VERSION, generate


def sha256_bytes(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def seal(pack_path: str | Path, salt: str, split: str, out_path: str | Path, note: Optional[str] = None,
         frozen_commit: Optional[str] = None) -> dict[str, Any]:
    pack_bytes = Path(pack_path).read_bytes()
    scenarios = generate(pack_path, split, salt)
    record = {
        "protocol_version": PROTOCOL_VERSION,
        "generator_version": GENERATOR_VERSION,
        "split": split,
        "sealed_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "pack_sha256": sha256_bytes(pack_bytes),
        "salt_sha256": sha256_bytes(salt.encode()),
        "frozen_methods_commit": frozen_commit,
        "n_scenarios": len(scenarios),
        "n_probes": sum(len(s.probes) for s in scenarios),
        "categories": sorted({s.category for s in scenarios}),
        "scenarios": {s.id: sha256_bytes(s.to_json().encode()) for s in scenarios},
        "note": note,
    }
    Path(out_path).parent.mkdir(parents=True, exist_ok=True)
    Path(out_path).write_text(json.dumps(record, indent=1) + "\n")
    return record


def verify(seal_path: str | Path, pack_path: str | Path, salt: str) -> list[str]:
    rec = json.loads(Path(seal_path).read_text())
    problems = []
    if sha256_bytes(Path(pack_path).read_bytes()) != rec["pack_sha256"]:
        problems.append("pack file differs from the sealed one")
    if sha256_bytes(salt.encode()) != rec["salt_sha256"]:
        problems.append("salt differs from the sealed one")
    got = {s.id: sha256_bytes(s.to_json().encode()) for s in generate(pack_path, rec["split"], salt)}
    for sid, h in rec["scenarios"].items():
        if got.get(sid) != h:
            problems.append(f"scenario {sid} differs or is missing")
    for sid in set(got) - set(rec["scenarios"]):
        problems.append(f"scenario {sid} was not sealed")
    return problems
