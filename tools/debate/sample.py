"""Draws the stratified sample for the hand check of stage one.

For every model and kind (named / theme) up to N hits are drawn at random (fixed seed) from
all stored arXiv weeks, plus every press hit. Writes a worksheet (JSON lines) with the
matched phrase in context; the judgments go into data/debate/check.json.

  python tools/debate/sample.py 12 [seed] > worksheet.jsonl
"""
import json
import random
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import RAW, load_codebook, read_json

N = int(sys.argv[1]) if len(sys.argv) > 1 else 12
rng = random.Random(int(sys.argv[2]) if len(sys.argv) > 2 else 20261204)
cb = load_codebook()
pool = {}
for p in sorted((RAW / "arxiv").glob("*.json")):
    r = read_json(p)
    for h in r["hits"]:
        for mid, kinds in h["m"].items():
            for kind, ctx in kinds.items():
                pool.setdefault((mid, kind), []).append(
                    {"src": "arxiv", "week": r["week"], "id": h["id"], "title": h["t"], "model": mid,
                     "kind": kind, "context": ctx})
out = []
for m in cb["models"]:
    for kind in ("named", "theme"):
        items = pool.get((m["id"], kind), [])
        rng.shuffle(items)
        out += items[:N]
for p in sorted((RAW / "press").glob("20*.json")):
    r = read_json(p)
    for k, h in r["hits"].items():
        for mid, kinds in h["m"].items():
            for kind, ctx in kinds.items():
                out.append({"src": h["s"], "week": r["week"], "id": k, "title": h["t"], "model": mid,
                            "kind": kind, "context": ctx})
for x in out:
    print(json.dumps(x, ensure_ascii=False))
print(json.dumps({"pool": {f"{a}/{b}": len(v) for (a, b), v in sorted(pool.items())}}), file=sys.stderr)
