"""Press side of the Debate monitor.

Reads the fixed panel in data/debate/feeds.json, keeps the items about AI (the whole feed
for AI-tag feeds, the codebook's AI filter for general feeds), matches title + teaser
against the codebook and files them by ISO week of publication in
data/debate/raw/press/<week>.json. Every AI item is kept as a hash (for the count);
only matching items keep title, link and the matched phrases. Teasers are not stored.

Run several times a day: RSS feeds hold only their latest items.
  python tools/debate/press.py
"""
import datetime as dt
import email.utils
import hashlib
import html
import json
import re
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import DATA, RAW, get, is_ai, load_codebook, match, read_json, week_id, write_json

KEEP_DAYS = 21            # items older than this are ignored (their week is closed)


def text_of(node):
    if node is None:
        return ""
    t = "".join(node.itertext()) if len(node) else (node.text or "")
    t = html.unescape(re.sub(r"<[^>]+>", " ", t))
    return " ".join(t.split())


def parse_date(s):
    s = (s or "").strip()
    if not s:
        return None
    try:
        d = email.utils.parsedate_to_datetime(s)
    except (TypeError, ValueError):
        try:
            d = dt.datetime.fromisoformat(s.replace("Z", "+00:00"))
        except ValueError:
            return None
    if d.tzinfo is None:
        d = d.replace(tzinfo=dt.timezone.utc)
    return d.astimezone(dt.timezone.utc)


def items_of(xml_bytes):
    root = ET.fromstring(xml_bytes)
    out = []
    for it in root.iter():
        tag = it.tag.rsplit("}", 1)[-1]
        if tag not in ("item", "entry"):
            continue
        f = {}
        for ch in it:
            n = ch.tag.rsplit("}", 1)[-1]
            if n == "link":
                f.setdefault("link", ch.get("href") or (ch.text or "").strip())
            elif n in ("title", "description", "summary", "pubDate", "published", "updated", "date", "guid", "id"):
                f.setdefault(n, text_of(ch) if n in ("title", "description", "summary") else (ch.text or "").strip())
        link = f.get("link") or f.get("guid") or f.get("id") or ""
        if not link:
            continue
        out.append({
            "title": f.get("title", ""),
            "teaser": f.get("description") or f.get("summary") or "",
            "link": link.split("?utm")[0],
            "date": parse_date(f.get("pubDate") or f.get("published") or f.get("date") or f.get("updated")),
        })
    return out


def key(link):
    return hashlib.sha1(link.encode("utf-8")).hexdigest()[:16]


def collect(code_new=None):
    cb = load_codebook()
    panel = json.loads((DATA / "feeds.json").read_text(encoding="utf-8"))
    now = dt.datetime.now(dt.timezone.utc)
    meta = read_json(RAW / "press" / "meta.json", {}) or {}
    meta.setdefault("started", now.isoformat(timespec="seconds"))
    weeks, new_hits, report = {}, [], {}
    for fd in panel["feeds"]:
        try:
            items = items_of(get(fd["url"], tries=3, pause=5, timeout=40))
        except Exception as e:
            report[fd["id"]] = f"failed: {str(e)[:120]}"
            meta.setdefault("failures", []).append({"feed": fd["id"], "at": now.isoformat(timespec="seconds")})
            meta["failures"] = meta["failures"][-200:]
            continue
        n_new = 0
        for it in items:
            d = it["date"] or now
            if (now - d).days > KEEP_DAYS:
                continue
            wid = week_id(d.date())
            if wid not in weeks:
                weeks[wid] = read_json(RAW / "press" / f"{wid}.json") or {"week": wid, "items": {}, "hits": {}}
            rec = weeks[wid]
            k = key(it["link"])
            text = it["title"] + ". " + it["teaser"]
            if k in rec["items"]:
                old = rec["hits"].get(k)
                if old and not old.get("k"):     # still unjudged (no key then, or a failed batch): retry
                    new_hits.append((wid, k, old, text))
                continue
            ai = fd.get("all_ai") or is_ai(cb, text)
            rec["items"][k] = {"s": fd["id"], "d": d.strftime("%Y-%m-%d"), "ai": bool(ai)}
            n_new += 1
            if not ai:
                continue
            m = match(cb, text)
            if m:
                h = {"s": fd["id"], "d": d.strftime("%Y-%m-%d"), "t": it["title"], "u": it["link"],
                     "l": fd["lang"], "m": m}
                rec["hits"][k] = h
                new_hits.append((wid, k, h, text))
        report[fd["id"]] = f"{len(items)} in feed, {n_new} new"
    if code_new and new_hits:
        code_new(new_hits)                       # stage two, if a key is configured
    for wid, rec in weeks.items():
        write_json(RAW / "press" / f"{wid}.json", rec)
    meta["last_run"] = now.isoformat(timespec="seconds")
    meta["last_report"] = report
    write_json(RAW / "press" / "meta.json", meta)
    return report, new_hits


if __name__ == "__main__":
    coder = None
    try:
        from llm import code_press_hits
        coder = code_press_hits
    except ImportError:
        pass
    rep, hits = collect(coder)
    for k, v in rep.items():
        print(f"{k:13} {v}")
    print(len(hits), "new hits")
