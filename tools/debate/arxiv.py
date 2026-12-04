"""arXiv side of the Debate monitor.

For each ISO week, fetch every preprint first submitted that week in cs.AI, cs.CL or cs.CY
(cross-lists included, each paper once), match title + abstract against the codebook, and
write data/debate/raw/arxiv/<week>.json: the week's total and the matching papers.
Abstracts are not stored in the repository; a local cache (tools/debate/.cache) keeps them
so the codebook can be re-applied without fetching again.

  python tools/debate/arxiv.py --recent            # last two completed weeks (the weekly job)
  python tools/debate/arxiv.py --from 2023-01-02 --to 2026-11-29   # backfill
  python tools/debate/arxiv.py --rematch           # re-apply the codebook to the cache
  python tools/debate/arxiv.py --rematch --from 2025-01-06   # ... to part of it
"""
import argparse
import datetime as dt
import gzip
import json
import sys
import time
import urllib.parse
import xml.etree.ElementTree as ET

sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parent))
from common import CACHE, RAW, get, load_codebook, match, read_json, week_id, week_range, weeks_between, write_json

API = "https://export.arxiv.org/api/query"
CATS = ["cs.AI", "cs.CL", "cs.CY"]
NS = {"a": "http://www.w3.org/2005/Atom", "os": "http://a9.com/-/spec/opensearch/1.1/",
      "x": "http://arxiv.org/schemas/atom"}
PAGE = 1000
FINAL_AFTER_DAYS = 4   # a week counts as final once fetched this many days after its Sunday


def fetch_week(wid):
    a, b = week_range(wid)
    q = "(" + " OR ".join(f"cat:{c}" for c in CATS) + ")" + \
        f" AND submittedDate:[{a:%Y%m%d}0000 TO {b:%Y%m%d}2359]"
    entries, start, total = {}, 0, None
    while True:
        url = API + "?" + urllib.parse.urlencode({
            "search_query": q, "start": start, "max_results": PAGE,
            "sortBy": "submittedDate", "sortOrder": "ascending"})
        for attempt in range(6):
            root = ET.fromstring(get(url, pause=15))
            total = int(root.findtext("os:totalResults", "0", NS))
            page = root.findall("a:entry", NS)
            if page or start >= total:
                break
            time.sleep(20 * (attempt + 1))     # the API sometimes returns an empty page; retry
        for e in page:
            aid = e.findtext("a:id", "", NS).rsplit("/abs/", 1)[-1].rsplit("v", 1)[0]
            entries[aid] = {
                "id": aid,
                "t": " ".join(e.findtext("a:title", "", NS).split()),
                "s": " ".join(e.findtext("a:summary", "", NS).split()),
                "d": e.findtext("a:published", "", NS)[:10],
                "c": [c.get("term") for c in e.findall("a:category", NS)],
            }
        start += PAGE
        time.sleep(3.2)                         # arXiv asks for one request every three seconds
        if start >= total:
            break
    return list(entries.values()), total


def cache_path(wid):
    return CACHE / "arxiv" / f"{wid}.json.gz"


def save_cache(wid, entries):
    p = cache_path(wid)
    p.parent.mkdir(parents=True, exist_ok=True)
    with gzip.open(p, "wt", encoding="utf-8") as f:
        json.dump(entries, f, ensure_ascii=False)


def load_cache(wid):
    p = cache_path(wid)
    if not p.exists():
        return None
    with gzip.open(p, "rt", encoding="utf-8") as f:
        return json.load(f)


def summarise(cb, wid, entries, fetched, api_total):
    hits = []
    for e in entries:
        m = match(cb, e["t"] + ". " + e["s"], context=70)
        if m:
            hits.append({"id": e["id"], "t": e["t"], "d": e["d"], "m": m})
    old = read_json(RAW / "arxiv" / f"{wid}.json", {}) or {}
    coded = {h["id"]: h.get("k") for h in old.get("hits", []) if h.get("k")}
    for h in hits:                              # keep stage-two coding already done
        if h["id"] in coded:
            h["k"] = coded[h["id"]]
    a, b = week_range(wid)
    return {
        "week": wid, "from": str(a), "to": str(b), "fetched": fetched,
        "final": dt.date.fromisoformat(fetched[:10]) >= b + dt.timedelta(days=FINAL_AFTER_DAYS),
        "total": len(entries), "api_total": api_total, "codebook": cb["version"],
        "hits": hits,
    }


def run_week(cb, wid, force=False):
    out = RAW / "arxiv" / f"{wid}.json"
    old = read_json(out)
    if old and old.get("final") and not force:
        return old, "kept"
    entries, api_total = fetch_week(wid)
    save_cache(wid, entries)
    fetched = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
    rec = summarise(cb, wid, entries, fetched, api_total)
    code_week(rec, entries)
    write_json(out, rec)
    return rec, "fetched"


def code_week(rec, entries):
    """Stage two for one week, if a key is configured."""
    try:
        import llm
    except ImportError:
        return 0
    if not llm.enabled():
        return 0
    return llm.code_arxiv_hits(rec, entries)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--recent", action="store_true")
    ap.add_argument("--from", dest="first")
    ap.add_argument("--to", dest="last")
    ap.add_argument("--rematch", action="store_true")
    ap.add_argument("--force", action="store_true")
    ap.add_argument("--code-weeks", type=int, default=0,
                    help="run stage two on the newest N stored weeks (needs the local cache)")
    a = ap.parse_args()
    cb = load_codebook()
    today = dt.date.today()
    last_sunday = today - dt.timedelta(days=today.weekday() + 1)
    if a.code_weeks:
        for p in sorted((RAW / "arxiv").glob("*.json"))[-a.code_weeks:]:
            rec = read_json(p)
            ent = load_cache(rec["week"])
            if ent is None:
                print("no cache, skipped", rec["week"]); continue
            n = code_week(rec, ent)
            write_json(p, rec)
            print(rec["week"], "coded", n)
        return
    if a.rematch:
        span = None
        if a.first:
            span = (week_id(dt.date.fromisoformat(a.first)),
                    week_id(dt.date.fromisoformat(a.last)) if a.last else "9999")
        for p in sorted((RAW / "arxiv").glob("*.json")):
            if span and not (span[0] <= p.stem <= span[1]):
                continue
            rec = read_json(p)
            ent = load_cache(rec["week"])
            if ent is None:
                print("no cache, skipped", rec["week"]); continue
            new = summarise(cb, rec["week"], ent, rec["fetched"], rec.get("api_total"))
            write_json(p, new)
            print(rec["week"], "rematched", len(new["hits"]))
        return
    if a.recent:
        weeks = [week_id(last_sunday - dt.timedelta(days=7)), week_id(last_sunday)]
    else:
        first = dt.date.fromisoformat(a.first)
        last = dt.date.fromisoformat(a.last) if a.last else last_sunday
        weeks = list(weeks_between(first, min(last, last_sunday)))
    for wid in weeks:
        t0 = time.time()
        try:
            rec, how = run_week(cb, wid, a.force)
        except Exception as e:
            print(wid, "FAILED", e, flush=True)
            continue
        print(f"{wid} {how} total={rec['total']} hits={len(rec['hits'])} final={rec['final']} "
              f"{time.time() - t0:.0f}s", flush=True)


if __name__ == "__main__":
    main()
