"""Search: a name, feud or place, looked for in what you already have and on YouTube.

  library(cfg, term)    your clips, and moments in downloaded interviews that aren't clips yet
  youtube(cfg, term)    interviews you could make clips from (no key needed, costs nothing)
  mentions(url, term)   how often, and where, a YouTube video's own captions say it (also free)

Picking a result carries the term along as the interview's "focus", so the clips it makes are
about what you searched for (see focus in screen.py, analyze.py and pipeline.py).
"""
import re
from pathlib import Path

from . import blocklist, db, ingest, news, screen, transcribe, ytdlp

CLUSTER = 60.0              # mentions closer than this are one moment
MIN_LENGTH, MAX_LENGTH = 300, 4 * 3600
NOT_INTERVIEWS = re.compile(r"\b(full match|highlights?|reacts?|reaction|entrance|theme song|wwe ?2k\d*|2k2\d|top \d+|"
                            r"predictions?|promo|trailer|preview|dark side of the ring|#shorts)\b", re.I)
# Ordinary words that are capitalized only because they start a sentence. Any other capitalized
# word before a surname is a first name: "Owen Hart" isn't Bret.
STARTERS = set("a after all and as at because before but by did even for from had he her him his how i if in is it its just "
               "like me my no not now of oh ok okay on or our she so that the their them then there they this to was we "
               "well were what when where which while who why with yeah yes you your mr".split())


def _tokens(text):
    """[(word for matching, word as written)]. "C.M. Punk's" and "c m punk" both give cm, punk."""
    out, initials = [], False
    for raw in re.split(r"[\s/—–-]+", str(text)):
        w = re.sub(r"[^\w]", "", re.sub(r"['’]s\b", "", raw.lower()))
        if not w:
            continue
        letter = len(w) == 1 and w.isalpha()
        if letter and initials:
            out[-1] = (out[-1][0] + w, out[-1][1] + raw)
        else:
            out.append((w, raw))
        initials = letter
    return out


class Term:
    """What was typed, and the ways it can turn up."""

    def __init__(self, text):
        self.text = " ".join(str(text or "").split())[:80]
        words = [w for w, _ in _tokens(self.text)]
        if len(words) > 1 and words[0] == "the" and len("".join(words[1:])) >= 6:
            words = words[1:]                           # "the Undertaker" is also just "Undertaker"
        self.words = words
        self.joined = "".join(words)                    # as in #CMPunk
        self.last = words[-1] if len(words) > 1 and words[0] != "the" and len(words[-1]) >= 4 else ""

    def __bool__(self):
        return len(self.joined) >= 2

    def find(self, tokens, known=False):
        """Positions of every mention. A surname alone counts once the full name has come up
        (or known: it's in the title), unless it follows somebody else's first name."""
        ws, n = [t[0] for t in tokens], len(self.words)
        full = [i for i in range(len(ws)) if ws[i:i + n] == self.words or (n > 1 and ws[i] == self.joined)]
        if not self.last or not (full or known):
            return full
        inside = {i + n - 1 for i in full}
        alone = []
        for i, w in enumerate(ws):
            if w != self.last or i in inside:
                continue
            before = tokens[i - 1] if i else None
            if before and before[1][:1].isupper() and before[0] not in STARTERS \
                    and not re.search(r"[.,!?;:]$", before[1]):
                continue
            alone.append(i)
        return sorted(full + alone)

    def within(self, text, known=False):
        return bool(self.find(_tokens(text), known))


def moments(term, timed, title=""):
    """(number of mentions, [{"t", "count", "text"}]) from [(seconds, text)], busiest first."""
    tokens, at = [], []
    for t, text in timed:
        new = _tokens(text)
        tokens += new
        at += [t] * len(new)
    hits = term.find(tokens, known=term.within(title))
    groups = []
    for i in hits:
        if groups and at[i] - at[groups[-1][-1]] <= CLUSTER:
            groups[-1].append(i)
        else:
            groups.append([i])
    out = []
    for g in groups:
        a, b = max(0, g[0] - 9), min(len(tokens), g[0] + 15)
        out.append({"t": round(at[g[0]], 1), "end": round(at[g[-1]], 1), "count": len(g),
                    "text": " ".join(r for _, r in tokens[a:b])})
    return len(hits), sorted(out, key=lambda m: (-m["count"], m["t"]))


# ── what you have ───────────────────────────────────────────────────────────

_said = {}                  # transcript path -> (modified, [(seconds, text)])


def _transcript(workdir):
    """A transcript's lines, remembered until the file changes."""
    path = Path(workdir or "") / "transcript.json"
    try:
        stamp = path.stat().st_mtime_ns
    except OSError:
        return []
    if _said.get(str(path), (0,))[0] != stamp:
        data = transcribe.load(workdir) or {}
        _said[str(path)] = (stamp, [(float(s["start"]), s["text"]) for s in data.get("segments", [])])
    return _said[str(path)][1]


def library(cfg, text):
    """{"clips": [...], "interviews": [...]} matching the term."""
    term = Term(text)
    if not term:
        raise ValueError("Type a name or a word to search for.")
    clips, by_iv = [], {}
    everything = {i["id"]: i for i in db.list_interviews()}
    for c in db.list_clips():
        if c["status"] == "rejected":
            continue
        iv = everything.get(c["interview_id"]) or {}
        gone = iv.get("source_path") and not Path(iv["source_path"]).exists()
        if gone and c["status"] not in ("rendered", "scheduled", "posted"):
            continue                                    # its video was cleaned up: Review hides it too
        by_iv.setdefault(c["interview_id"], []).append(c)
        lines = [l for l in _transcript(iv.get("workdir")) if c["start"] - 8 <= l[0] < c["end"]]
        known = term.within(iv.get("title"))
        said, _ = moments(term, lines, iv.get("title"))
        by = term.within(c.get("speaker"))
        about = any(term.within(c.get(k), known) for k in ("title", "caption", "hook", "hashtags", "why"))
        match = term.within(c.get("gameplay_hint"))
        if not (by or about or match or said):
            continue
        clips.append({"clip": c, "by": by, "about": about, "match": match, "said": said,
                      "rank": 4 * about + 3 * by + match + min(said, 8) / 4})
    clips.sort(key=lambda r: (-r["rank"], -r["clip"]["rating"], -r["clip"]["id"]))

    found = []
    for iv in everything.values():
        if iv["status"] == "archived":
            continue
        n, spots = moments(term, _transcript(iv.get("workdir")), iv.get("title"))
        # Leave out what's in a clip already: those are listed above.
        free = [m for m in spots if not any(c["start"] - 5 <= m["t"] <= c["end"] + 5
                                            for c in by_iv.get(iv["id"], []))]
        named = term.within(iv.get("title")) or term.within(iv.get("speakers"))
        if free or (named and not n):
            found.append({"interview": iv, "mentions": n, "moments": free, "named": named})
    found.sort(key=lambda r: (-sum(m["count"] for m in r["moments"]), -r["interview"]["id"]))
    return {"term": term.text, "clips": clips, "interviews": found}


# ── YouTube ─────────────────────────────────────────────────────────────────

QUERIES = ("{t} shoot interview", "{t} interview stories wrestling", "{t} wrestling podcast interview")


def youtube(cfg, text, limit=14):
    """Interviews worth a look, best first. Skips match footage, promotion-owned shows and anything
    under five minutes; ones you already have are left to the sections above."""
    term, rules, out, failed = Term(text), blocklist.load(), {}, None
    have = {ingest.video_key(i["url"]) for i in db.list_interviews() if i.get("url") and i["status"] != "archived"}
    for p in news.load_picks(cfg):                      # already found on Home, with its stories counted
        stories = [s["title"] for s in (p.get("screen") or {}).get("stories", [])]
        if ingest.video_key(p["url"]) not in have and any(term.within(x) for x in [p["title"], *stories]):
            out[p["url"]] = dict(url=p["url"], title=p["title"], channel=p.get("channel") or "",
                                 duration=p.get("duration") or 0, views=p.get("views") or 0, rank=-1)
    for query in QUERIES:
        try:
            results = news.youtube_search(query.format(t=term.text), 12)
        except Exception as e:
            failed = e
            continue
        for at, c in enumerate(results):
            if ingest.video_key(c["url"]) in have or blocklist.reason(c["channel"], c["title"], rules) \
                    or not MIN_LENGTH <= c["duration"] <= MAX_LENGTH or NOT_INTERVIEWS.search(c["title"]):
                continue
            rank = at + (0 if term.within(c["title"]) else 12)
            if c["url"] not in out or rank < out[c["url"]]["rank"]:
                out[c["url"]] = dict(c, rank=rank)
    if failed and not out:
        raise RuntimeError(f"YouTube search didn't work: {str(failed)[:200]}")
    return sorted(out.values(), key=lambda c: c["rank"])[:limit]


def mentions(url, text, cfg=None):
    """{"available", "count", "moments"} from the video's own captions."""
    try:
        meta, cues = screen.fetch_captions(url, cfg)
    except Exception as e:
        return {"available": False, "reason": str(e)[:160], "blocked": ytdlp.asked_to_sign_in(e)}
    if not cues:
        return {"available": False, "reason": "no English captions"}
    n, spots = moments(Term(text), cues, meta["title"])
    return {"available": True, "count": n, "moments": spots[:3], "spots": len(spots)}


def add(cfg, url, title, text, duration=0):
    """Put a YouTube result in Your interviews, to be clipped for the searched term."""
    if not re.match(r"https://www\.youtube\.com/watch\?v=[\w-]{11}$", url or ""):
        raise ValueError("Not a YouTube link.")
    have = ingest.already_added(url)
    if have:
        raise ValueError(f"That video is already in Your interviews: “{have['title']}”.")
    term = Term(text)
    iid = ingest.add_url(cfg, url, "None / unknown")
    db.update_interview(iid, title=title or url, duration=float(duration or 0), topic=term.text, focus=term.text,
                        pick_reason=f"Searched for {term.text}")
    return iid
