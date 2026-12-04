"""Stage two of the Debate monitor: Claude reads each stage-one hit and says how it relates
to the mental model it matched.

  argues     the text takes up the question the model poses (does the machine understand,
             is fluent output knowledge, can the servant be stopped ...)
  uses       the text uses the term or names the figure, but treats the matter as a technical
             or everyday one without taking up the question
  unrelated  the match is a false positive: another sense of the word, another person

Claude only judges the candidates stage one found; it adds nothing. Runs only when
ANTHROPIC_API_KEY is set (a GitHub Actions secret); without it stage one stands alone.
The verdict and a one-sentence reason are stored with the hit as "k".
"""
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import load_codebook

MODEL = "claude-opus-5-5"
BATCH = 20
MAX_TEXT = 1800


def enabled():
    return bool(os.environ.get("ANTHROPIC_API_KEY"))


def system_prompt(cb):
    lines = [
        "You code texts for a research site on the philosophical predecessors of AI. The site "
        "edits historical texts and names thirteen 'mental models' they contain. A deterministic "
        "matcher has flagged current texts (arXiv abstracts, press headlines with teasers) because "
        "they name a figure of the corpus or use a phrase linked to one of the models. For each "
        "flagged pair (text, model) decide one verdict:",
        "- argues: the text takes up the question the model poses, as a question: whether machines "
        "understand or originate, whether fluent output is knowledge, whether the hidden human is "
        "the real worker, whether the made servant can be controlled, whether thought is "
        "calculation, and so on. A paper that measures or reduces a phenomenon argues only if it "
        "also says what the phenomenon shows about machines and minds.",
        "- uses: the text uses the term or names the figure, but treats the matter as a technical "
        "problem, a product feature, a benchmark, a news item or a figure of speech, without taking "
        "up the question.",
        "- unrelated: the match is a false positive - another sense of the word, another person or "
        "thing of the same name (an institute, a dataset, a product, an acronym), or a phrase that "
        "only looks like the pattern.",
        "Judge only from the text given. Write the reason in one short English sentence that "
        "points to what in the text decides it. Do not praise or criticise the text.",
        "",
        "The models:",
    ]
    for m in cb["models"]:
        lines.append(f"- {m['id']}: {m['label']}. {m['claim']}")
    return "\n".join(lines)


SCHEMA = {
    "type": "object",
    "properties": {
        "codes": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "item": {"type": "string"},
                    "model": {"type": "string"},
                    "verdict": {"type": "string", "enum": ["argues", "uses", "unrelated"]},
                    "why": {"type": "string"},
                },
                "required": ["item", "model", "verdict", "why"],
                "additionalProperties": False,
            },
        }
    },
    "required": ["codes"],
    "additionalProperties": False,
}


def code_items(items, log=print):
    """items: [{"key", "source", "title", "text", "candidates": [model ids]}]
    returns {key: {model: {"v": verdict, "w": why}}}"""
    if not items or not enabled():
        return {}
    import anthropic                               # only needed when a key is configured
    client = anthropic.Anthropic(max_retries=4)
    cb = load_codebook()
    system = system_prompt(cb)
    valid = {m["id"] for m in cb["models"]}
    out = {}
    for i in range(0, len(items), BATCH):
        chunk = items[i:i + BATCH]
        body = []
        for it in chunk:
            body.append({"item": it["key"], "source": it["source"], "title": it["title"],
                         "text": it["text"][:MAX_TEXT], "models_to_judge": it["candidates"]})
        prompt = ("Judge every (item, model) pair listed in models_to_judge, one code per pair.\n\n"
                  + json.dumps(body, ensure_ascii=False, indent=1))
        try:
            resp = client.beta.messages.create(
                model=MODEL,
                max_tokens=16000,
                betas=["server-side-fallback-2026-07-01"],
                fallbacks="default",
                system=system,
                output_config={"effort": "medium",
                               "format": {"type": "json_schema", "schema": SCHEMA}},
                messages=[{"role": "user", "content": prompt}],
            )
        except anthropic.APIError as e:
            log(f"stage two: batch {i // BATCH} failed: {e}")
            continue
        if resp.stop_reason != "end_turn":
            log(f"stage two: batch {i // BATCH} stopped with {resp.stop_reason}")
            continue
        text = next((b.text for b in resp.content if b.type == "text"), "")
        try:
            codes = json.loads(text)["codes"]
        except (ValueError, KeyError):
            log(f"stage two: batch {i // BATCH} returned no valid JSON")
            continue
        wanted = {(it["key"], c) for it in chunk for c in it["candidates"]}
        for c in codes:
            if (c["item"], c["model"]) in wanted and c["model"] in valid:
                out.setdefault(c["item"], {})[c["model"]] = {"v": c["verdict"], "w": c["why"].strip()}
        log(f"stage two: batch {i // BATCH}: {len(codes)} codes")
    return out


def code_press_hits(new_hits):
    """Called by press.py with [(week, key, hit, text)]; writes the verdicts into the hits."""
    items = [{"key": k, "source": h["s"], "title": h["t"], "text": text,
              "candidates": sorted(h["m"])} for _w, k, h, text in new_hits]
    res = code_items(items)
    for _w, k, h, _t in new_hits:
        if k in res:
            h["k"] = res[k]


def code_arxiv_hits(rec, entries):
    """Codes the hits of one arXiv week that have no verdict yet; entries carry the abstracts."""
    by_id = {e["id"]: e for e in entries}
    todo = [h for h in rec["hits"] if not h.get("k") and h["id"] in by_id]
    items = [{"key": h["id"], "source": "arXiv", "title": h["t"], "text": by_id[h["id"]]["s"],
              "candidates": sorted(h["m"])} for h in todo]
    res = code_items(items)
    for h in todo:
        if h["id"] in res:
            h["k"] = res[h["id"]]
    return len(res)
