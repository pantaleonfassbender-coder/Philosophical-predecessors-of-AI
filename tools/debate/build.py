"""Builds data/debate/series.json from the weekly raw files.

For every week and source: the number of texts (arXiv: all preprints in cs.AI/cs.CL/cs.CY;
press: all items about AI in the panel), and for each line and each model the number of texts
that name a figure ('named'), use a debate phrase ('theme'), or either ('any'). A text counts
once per line and once per model, however many patterns it matches. Where stage two has run,
the verdicts are counted too (argues / uses / unrelated, per model and per line).

  python tools/debate/build.py
"""
import datetime as dt
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import DATA, LINES, RAW, load_codebook, read_json, week_range, write_json

VERDICTS = ["argues", "uses", "unrelated"]


def tally(hits, line_of):
    """hits: iterable of {"m": {...}, "k": {...}?}"""
    L = {l: [0, 0, 0] for l in LINES}            # named, theme, any
    M = {}
    KL = {l: [0, 0, 0] for l in LINES}           # argues, uses, unrelated (best verdict per text)
    KM = {}
    coded = 0
    for h in hits:
        lines_named, lines_theme = set(), set()
        for mid, kinds in h["m"].items():
            row = M.setdefault(mid, [0, 0, 0])
            if "named" in kinds:
                row[0] += 1; lines_named.add(line_of[mid])
            if "theme" in kinds:
                row[1] += 1; lines_theme.add(line_of[mid])
            row[2] += 1
        for l in lines_named:
            L[l][0] += 1
        for l in lines_theme:
            L[l][1] += 1
        for l in lines_named | lines_theme:
            L[l][2] += 1
        k = h.get("k")
        if k:
            coded += 1
            best = {}
            for mid, c in k.items():
                v = VERDICTS.index(c["v"]) if c.get("v") in VERDICTS else 2
                KM.setdefault(mid, [0, 0, 0])[v] += 1
                l = line_of.get(mid)
                if l:
                    best[l] = min(best.get(l, 2), v)
            for l, v in best.items():
                KL[l][v] += 1
    out = {"L": L, "M": M}
    if coded:
        out.update({"coded": coded, "KL": KL, "KM": KM})
    return out


def main():
    cb = load_codebook()
    line_of = {m["id"]: m["linie"] for m in cb["models"]}
    today = dt.date.today()

    arx = []
    for p in sorted((RAW / "arxiv").glob("*.json")):
        r = read_json(p)
        row = {"w": r["week"], "n": r["total"], "final": r["final"], "h": len(r["hits"])}
        row.update(tally(r["hits"], line_of))
        arx.append(row)

    meta = read_json(RAW / "press" / "meta.json", {}) or {}
    started = dt.date.fromisoformat(meta["started"][:10]) if meta.get("started") else None
    prs = []
    for p in sorted((RAW / "press").glob("20*.json")):
        r = read_json(p)
        a, b = week_range(r["week"])
        items = r["items"].values()
        row = {"w": r["week"], "n": sum(1 for x in items if x["ai"]), "all": len(r["items"]),
               "h": len(r["hits"]),
               "complete": bool(started and started <= a and b < today),
               "running": a <= today <= b}
        row.update(tally(r["hits"].values(), line_of))
        prs.append(row)

    write_json(DATA / "series.json", {
        "generated": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
        "codebook": cb["version"],
        "arxiv": {"categories": ["cs.AI", "cs.CL", "cs.CY"], "weeks": arx},
        "press": {"started": meta.get("started"), "last_run": meta.get("last_run"),
                  "weeks": prs},
    }, compact=True)
    print(f"series.json: {len(arx)} arXiv weeks, {len(prs)} press weeks")


if __name__ == "__main__":
    main()
