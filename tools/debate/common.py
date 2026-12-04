"""Shared pieces of the Debate monitor: paths, ISO weeks, the codebook matcher, HTTP.

The monitor counts how often current texts about AI (arXiv preprints, a fixed panel of
press feeds) name the figures of the corpus or use the debate phrases their arguments
anticipated. Matching is deterministic: data/debate/codebook.json, nothing else.
Standard library only, so it runs unchanged on GitHub Actions and on this machine."""
import datetime as dt
import gzip
import json
import re
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DATA = ROOT / "data" / "debate"
RAW = DATA / "raw"
CACHE = Path(__file__).resolve().parent / ".cache"   # local only, git-ignored
UA = "Calculemus-debate-monitor/1.0 (+https://philosophical-predecessors-of-ai.netlify.app/#/debate)"
LINES = ["logic", "maschine", "gegen", "wort"]


# ------------------------------------------------------------------ weeks
def week_id(d: dt.date) -> str:
    y, w, _ = d.isocalendar()
    return f"{y}-W{w:02d}"


def week_start(wid: str) -> dt.date:
    y, w = wid.split("-W")
    return dt.date.fromisocalendar(int(y), int(w), 1)


def week_range(wid: str):
    s = week_start(wid)
    return s, s + dt.timedelta(days=6)


def weeks_between(first: dt.date, last: dt.date):
    d = first - dt.timedelta(days=first.weekday())
    while d <= last:
        yield week_id(d)
        d += dt.timedelta(days=7)


# --------------------------------------------------------------- codebook
def load_codebook():
    cb = json.loads((DATA / "codebook.json").read_text(encoding="utf-8"))
    flags = re.I | re.U
    cb["_ai"] = re.compile(cb["ai_filter"], flags)
    for m in cb["models"]:
        m["_not"] = [re.compile(p, flags) for p in m.get("not", [])]
        m["_named"] = [(p, re.compile(p, flags)) for p in m.get("named", [])]
        m["_theme"] = [(p, re.compile(p, flags)) for p in m.get("theme", [])]
    return cb


def is_ai(cb, text: str) -> bool:
    return bool(cb["_ai"].search(text))


def match(cb, text: str, context: int = 0):
    """Return {model_id: {"named": [...], "theme": [...]}} for every model that matches.
    Each entry is the matched string, or with context>0 a short window around it."""
    out = {}
    for m in cb["models"]:
        t = text
        for rx in m["_not"]:
            t = rx.sub(" ", t)
        found = {}
        for kind in ("named", "theme"):
            hits = []
            for _p, rx in m["_" + kind]:
                for mo in rx.finditer(t):
                    if context:
                        a, b = max(0, mo.start() - context), min(len(t), mo.end() + context)
                        s = ("…" if a else "") + t[a:b].strip() + ("…" if b < len(t) else "")
                    else:
                        s = mo.group(0)
                    s = re.sub(r"\s+", " ", s)
                    if s not in hits:
                        hits.append(s)
            if hits:
                found[kind] = hits[:4]
        if found:
            out[m["id"]] = found
    return out


# ------------------------------------------------------------------- http
def get(url: str, tries: int = 5, pause: float = 10.0, timeout: int = 90) -> bytes:
    last = None
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept-Encoding": "gzip"})
            with urllib.request.urlopen(req, timeout=timeout) as r:
                body = r.read()
                if r.headers.get("Content-Encoding") == "gzip":
                    body = gzip.decompress(body)
                return body
        except Exception as e:  # network hiccups, 429, 503
            last = e
            time.sleep(pause * (i + 1))
    raise RuntimeError(f"GET failed after {tries} tries: {url}: {last}")


def read_json(p: Path, default=None):
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return default


def write_json(p: Path, obj, compact=False):
    p.parent.mkdir(parents=True, exist_ok=True)
    if compact:
        txt = json.dumps(obj, ensure_ascii=False, separators=(",", ":"))
    else:
        txt = json.dumps(obj, ensure_ascii=False, indent=1)
    p.write_text(txt + "\n", encoding="utf-8")
