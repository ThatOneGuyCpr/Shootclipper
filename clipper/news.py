"""Find out what wrestling fans care about right now, then find interviews that speak to it.

Stage 1 (scout): Claude + web search -> this week's topics, each with YouTube search queries.
Stage 2 (discover): yt-dlp searches YouTube for those queries (no download) -> candidate list.
Stage 3 (rank): Claude picks the candidates most likely to contain timely, clippable moments.
"""
import datetime as dt
import json
import re
from pathlib import Path

from . import blocklist, config, db, ingest, jobs, llm, models, screen, util, ytdlp

WEB_SEARCH_TOOL = {"type": "web_search_20260318", "name": "web_search", "max_uses": 5,
                   "response_inclusion": "excluded"}

TOPICS_SCHEMA = {
    "type": "object",
    "properties": {
        "as_of": {"type": "string"},
        "topics": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "topic": {"type": "string", "description": "short label"},
                    "why_now": {"type": "string", "description": "one sentence, with the date if relevant"},
                    "people": {"type": "array", "items": {"type": "string"}},
                    "urgency": {"type": "integer", "minimum": 1, "maximum": 5,
                                "description": "5 = peaks in the next few days"},
                    "peak_date": {"type": "string", "description": "YYYY-MM-DD the topic peaks, or ''"},
                    "youtube_queries": {"type": "array", "items": {"type": "string"},
                                        "description": "2-3 YouTube searches likely to surface interviews (not match footage) about this"},
                },
                "required": ["topic", "why_now", "people", "urgency", "peak_date", "youtube_queries"],
            },
        },
    },
    "required": ["as_of", "topics"],
}

PICKS_SCHEMA = {
    "type": "object",
    "properties": {
        "picks": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "url": {"type": "string"},
                    "topic": {"type": "string"},
                    "why": {"type": "string"},
                    "score": {"type": "integer", "minimum": 1, "maximum": 10},
                    "era": {"type": "string", "enum": ["old_school", "recent"],
                            "description": "old_school: recorded roughly 10+ years ago"},
                    "year": {"type": "string", "description": "best guess at the year it was recorded, or ''"},
                },
                "required": ["url", "topic", "why", "score", "era", "year"],
            },
        }
    },
    "required": ["picks"],
}

SCOUT_PROMPT = """Today is {today}. You're the research desk for a TikTok channel that posts clips from
wrestling interviews: old shoot interviews (RF Video, Kayfabe Commentaries, Highspots, YouShoot),
podcasts and sit-downs (Inside the Ropes, Something to Wrestle, 83 Weeks, Chris Van Vliet and similar).

Search the web for what wrestling fans are talking about THIS WEEK and in the next two weeks:
upcoming premium live events and their main matches, returns, debuts, retirements, deaths and
anniversaries, injuries, contract news, feuds (on-screen and real), viral moments, big podcast
quotes making headlines. Prefer reputable wrestling news outlets.

Finish with a plain-text list of 6-10 topics, ranked by how much an interview clip about them
would ride current attention. For each give: a short label, why it matters right now (with dates),
the people involved, urgency 1-5 (5 = peaks in the next few days), the peak date if there is one,
and 2-3 YouTube searches that would find long INTERVIEWS where someone tells stories about the
people involved (shoot interviews, podcast sit-downs; old interviews count if they're newly
relevant). Avoid searches that would surface official match footage, news recaps or reactions."""

STRUCTURE_PROMPT = """Today is {today}. Convert these research notes into the topic list, keeping
the order and every topic. Use '' for peak_date when none is given.

NOTES:
{notes}"""

RANK_PROMPT = """Today is {today}. Pick the YouTube videos most worth clipping for a wrestling TikTok
channel this week.

The channel posts STORIES: anecdotes told by someone who was there (backstage fights, ribs,
firings, road stories, run-ins with bosses, how famous moments really happened).

The channel wants a real mix of eras. About {old_share} of the picks should be OLD-SCHOOL
interviews: shoots and sit-downs recorded roughly 10 to 20 years ago (RF Video, Kayfabe
Commentaries, Highspots, YouShoot, old radio and TV interviews and the like), where veterans
ramble about the road, ribs, bookers and the locker room. These don't need a news hook. The
rest can be recent podcasts and sit-downs. Don't let one show dominate: at most two picks from
the same show or host. Judge each video's era from its title, channel and year mentions
(re-uploads of old shoots count as old-school) and set "era" and "year" to match.

What makes a strong pick, in order:
1. Long-form storytelling: a shoot interview, podcast sit-down or career-retrospective
   conversation where the guest tells stories firsthand. Titles and channels that suggest
   "stories", "backstage", "the truth about", "career", "untold" are good signs.
2. A connection to a person or story currently in the news (a boost for recent picks, never
   required for old-school ones).
3. Recognizable names, and enough length to hold several stories (20+ minutes ideal).
Weak picks: news recap channels reading headlines, reaction videos, predictions, fantasy
booking, panel debates, match footage, promo clips. Stronger channels: {channels}.
Prefer videos that have NOT already been clipped by the channel.
Never pick a show that WWE or AEW owns, produces or co-produces, or one hosted by their current
on-air talent or broadcasters (for example Stephanie McMahon's What's Your Story, The Undertaker's
Six Feet Under, Renee Paquette's The Sessions). Those get taken down. A promotion's wrestler
appearing as a guest on an independent show is fine.
In "why", say what stories the video likely holds.

CURRENT TOPICS:
{topics}

CANDIDATES:
{candidates}

Return up to 6 picks, best first. Use the exact URLs given."""

OLD_SCHOOL_SHARE = {"third": (1 / 3, "a third"), "half": (0.5, "half"), "most": (2 / 3, "two thirds")}

OLD_SCHOOL_SEARCHES = ["{name} shoot interview", "{name} RF Video shoot interview",
                       "{name} Kayfabe Commentaries", "{name} YouShoot", "{name} full shoot interview stories"]


def _client():
    return llm.client()


def _dump(block):
    return block.model_dump(exclude_none=True) if hasattr(block, "model_dump") else block


def news_path(cfg):
    return Path(cfg["workspace"]) / "news.json"


def load_news(cfg):
    n = util.read_json(news_path(cfg))
    return n if isinstance(n, dict) and n.get("topics") else None


def news_is_fresh(cfg):
    n = load_news(cfg)
    if not n:
        return False
    try:
        age = dt.datetime.now() - dt.datetime.fromisoformat(n["fetched_at"])
    except (KeyError, ValueError):
        return False
    return age.total_seconds() < float(cfg.get("news_refresh_days", 2)) * 86400


@llm.friendly
def scout(cfg, log):
    """Stage 1. Web-search the week in wrestling; returns and caches topics.

    Research runs with web search and ends in plain-text notes; a second, small call
    turns the notes into structured topics (structured outputs can't share a request
    with web search citations).
    """
    model = models.main(cfg)
    client = _client()
    today = dt.date.today().isoformat()
    messages = [{"role": "user", "content": SCOUT_PROMPT.format(today=today)}]
    total, notes = 0.0, ""
    log("   scouting this week's wrestling news…")
    for _ in range(6):
        resp, model = llm.with_fallback(
            model, lambda m: _search_turn(client, model=m, messages=messages))
        searches = getattr(getattr(resp.usage, "server_tool_use", None), "web_search_requests", 0) or 0
        total += llm.spend("news", model, [resp], searches)
        notes += "".join(getattr(b, "text", "") for b in resp.content
                         if getattr(b, "type", "") == "text")
        if resp.stop_reason != "pause_turn":
            break
        messages.append({"role": "assistant", "content": [_dump(b) for b in resp.content]})
    if not notes.strip():
        raise RuntimeError("News scout came back empty.")
    result, responses = llm.structured(
        client, model=model, schema=TOPICS_SCHEMA, max_tokens=4000,
        messages=[{"role": "user", "content": STRUCTURE_PROMPT.format(today=today, notes=notes)}])
    total += llm.spend("news", model, responses)
    if not result.get("topics"):
        raise RuntimeError("News scout didn't return topics.")
    result["fetched_at"] = dt.datetime.now().isoformat(timespec="seconds")
    result["cost"] = round(total, 4)
    util.write_json(news_path(cfg), result, indent=2)
    log(f"   {len(result['topics'])} topics found, about ${total:.3f}")
    return result


def _search_turn(client, *, model, messages):
    """One web-search turn, streamed so Stop works while Claude is searching."""
    with client.messages.stream(model=model, max_tokens=6000, tools=[WEB_SEARCH_TOOL],
                                messages=messages) as stream:
        for _ in stream:
            jobs.check()
        return stream.get_final_message()


def topics_text(news, limit=10):
    if not news:
        return "(no current-events data)"
    out = []
    for t in sorted(news.get("topics", []), key=lambda t: -t.get("urgency", 0))[:limit]:
        when = f" (peaks {t['peak_date']})" if t.get("peak_date") else ""
        out.append(f"- [{t.get('urgency', 3)}/5] {t['topic']}{when}: {t['why_now']} "
                   f"People: {', '.join(t.get('people', []))}")
    return "\n".join(out)


def _load_list(name):
    p = config.APP_DIR / name
    if not p.exists():
        return []
    return [l.strip() for l in p.read_text(encoding="utf-8").splitlines()
            if l.strip() and not l.startswith("#")]


def youtube_search(query, n=6):
    opts = {"quiet": True, "no_warnings": True, "extract_flat": True, "skip_download": True}
    with ytdlp.session() as yt_dlp, yt_dlp.YoutubeDL(opts) as ydl:
        res = ydl.extract_info(f"ytsearch{n}:{query}", download=False)
    out = []
    for e in res.get("entries") or []:
        vid = e.get("id")
        if not vid:
            continue
        out.append({
            "url": f"https://www.youtube.com/watch?v={vid}",
            "title": e.get("title") or "",
            "channel": e.get("channel") or e.get("uploader") or "",
            "duration": int(e.get("duration") or 0),
            "views": int(e.get("view_count") or 0),
        })
    return out


def discover(cfg, news, log):
    """Stages 2 and 3. Returns ranked picks and saves them to picks.json."""
    rules = blocklist.load()
    preferred = _load_list("channels.txt")
    done = {ingest.video_key(u) for u in {i["url"] for i in db.list_interviews() if i.get("url")} | dismissed()}
    seen = set()
    lanes = {"news": [], "old": []}
    topics = sorted(news.get("topics", []), key=lambda t: -t.get("urgency", 0))[:6]
    searches = [("news", q, t["topic"], 6) for t in topics for q in t.get("youtube_queries", [])[:2]]
    searches += [("old", q, "Old-school stories", 8) for q in old_school_queries(cfg)]
    log(f"   searching YouTube for {len(topics)} topics and some old-school shoots…")

    def search():
        failed = 0
        for lane, q, label, n in searches:
            try:
                jobs.check()
                for c in youtube_search(q, n):
                    if c["url"] in seen or ingest.video_key(c["url"]) in done:
                        continue
                    if blocklist.reason(c["channel"], c["title"], rules):
                        continue
                    if not (180 <= c["duration"] <= 3 * 3600):
                        continue
                    seen.add(c["url"])
                    c["found_for"] = label
                    lanes[lane].append(c)
            except jobs.Cancelled:
                raise
            except Exception as e:
                failed += 1
                log(f"   search failed for '{q}': {str(e)[:80]}")
        nonlocal cands
        cands = _alternate(lanes["news"], lanes["old"])
        return failed

    cands = []

    # Every search failing usually means YouTube changed something: get a newer yt-dlp and retry.
    if search() and not cands and ytdlp.update(log):
        search()
    if not cands:
        raise RuntimeError("YouTube search returned nothing usable.")
    log(f"   ranking {len(cands)} candidates…")
    lines = [f"- {c['url']} | {c['title']} | channel: {c['channel']} | "
             f"{c['duration'] // 60} min | {c['views']:,} views | found for: {c['found_for']}"
             for c in cands[:70]]
    share, share_words = OLD_SCHOOL_SHARE.get(cfg.get("old_school_share", "half"), OLD_SCHOOL_SHARE["half"])
    model = models.main(cfg)
    client = _client()
    result, responses = llm.structured(
        client, model=model, schema=PICKS_SCHEMA, max_tokens=2500,
        messages=[{"role": "user", "content": RANK_PROMPT.format(
            today=dt.date.today().isoformat(), channels=", ".join(preferred[:20]) or "n/a", old_share=share_words,
            topics=topics_text(news), candidates="\n".join(lines))}])
    picks = result.get("picks", [])
    by_url = {c["url"]: c for c in cands}
    picks = [dict(p, **{k: by_url[p["url"]].get(k, 0) for k in ("title", "channel", "duration", "views")})
             for p in picks if p["url"] in by_url]
    cost = llm.spend("ranking", model, responses)
    log(f"   {len(picks)} picks, about ${cost:.3f}")
    if cfg.get("transcribe_mode", "stories") == "stories":
        picks = screen_picks(cfg, picks, log)
    picks = mix(picks, share)
    # Keep earlier finds you haven't used or turned down; new ones go first.
    fresh = {p["url"] for p in picks}
    keep = [p for p in load_picks(cfg) if p["url"] not in fresh and ingest.video_key(p["url"]) not in done]
    util.write_json(Path(cfg["workspace"]) / "picks.json", (picks + keep)[:24], indent=2)
    return picks


def _alternate(a, b):
    out = []
    for i in range(max(len(a), len(b))):
        out += a[i:i + 1] + b[i:i + 1]
    return out


def host(channel):
    """One key per show, so a host's main and clips channels count as the same show."""
    c = re.sub(r"[^a-z0-9 ]", "", (channel or "").lower())
    if "van vliet" in c:
        return "chris van vliet"
    c = re.sub(r"^(insight with|the)\s+|\s+(podcast|clips|show|official|tv)$", "", c.strip())
    return c.strip()


def mix(picks, share, per_host=2):
    """Order picks so old-school and recent interviews take turns at the given share, and
    no show gets more than per_host spots before every other show has had its turn.
    Order within each era is kept."""
    counts, first, extra = {}, [], []
    for p in picks:
        k = host(p.get("channel", ""))
        counts[k] = counts.get(k, 0) + 1
        (first if counts[k] <= per_host else extra).append(p)
    old = [p for p in first if p.get("era") == "old_school"]
    new = [p for p in first if p.get("era") != "old_school"]
    out = []
    while old or new:
        n_old = sum(1 for p in out if p.get("era") == "old_school")
        want_old = n_old < share * (len(out) + 1)
        out.append((old if (want_old and old) or not new else new).pop(0))
    return out + extra


def old_school_queries(cfg, k=4):
    """A few searches for old shoots, rotating through the old-school names list so the same
    people don't come up every time."""
    import random
    names = _load_list("old_school.txt")
    if not names:
        return []
    state_path = Path(cfg["workspace"]) / "old_school_recent.json"
    recent = util.read_json(state_path, [])
    recent = recent if isinstance(recent, list) else []
    fresh = [n for n in names if n not in recent] or names
    chosen = random.sample(fresh, min(k, len(fresh)))
    util.write_json(state_path, (recent + chosen)[-max(1, len(names) - k):], indent=1)
    return [random.choice(OLD_SCHOOL_SEARCHES).format(name=n) for n in chosen]


def screen_picks(cfg, picks, log):
    """Read each pick's captions and count its stories. Picks with no real stories are
    dropped; the rest are ordered by how story-rich they are. Picks whose captions can't
    be read stay in, unscreened."""
    from concurrent.futures import ThreadPoolExecutor
    if not picks:
        return picks
    log(f"   reading captions for {len(picks)} interviews to count their stories…")
    client = _client()

    def one(p):
        try:
            return screen.screen_url(cfg, p["url"], client)
        except jobs.Cancelled:
            raise
        except Exception as e:
            return {"available": False, "reason": str(e)[:160]}

    with ThreadPoolExecutor(max_workers=3) as pool:
        results = list(pool.map(one, picks))
    jobs.check()
    out, cost, dropped = [], 0.0, 0
    for p, r in zip(picks, results):
        cost += r.get("cost", 0) or 0
        if not r.get("available"):
            out.append(dict(p, screen=None))
            continue
        if r["story_count"] == 0:
            dropped += 1
            dismiss(p["url"])            # don't search it up and screen it again next time
            log(f"   skipped “{p['title'][:60]}”: no real stories in it")
            continue
        out.append(dict(p, screen={k: r[k] for k in ("stories", "summary", "story_count",
                                                     "story_minutes", "score", "top", "duration")}))
    # Story-rich first. Unscreened picks sit behind anything with a couple of good stories.
    out.sort(key=lambda p: -(p["screen"]["score"] if p.get("screen") else 2.5))
    n = sum(1 for p in out if p.get("screen"))
    log(f"   {n} screened, {dropped} dropped, about ${cost:.3f}")
    return out


def load_picks(cfg):
    p = util.read_json(Path(cfg["workspace"]) / "picks.json", [])
    return p if isinstance(p, list) else []


def _dismissed_path():
    return config.APP_DIR / "dismissed.json"


def dismissed(cfg=None):
    """URLs you turned down with Not this. They never come back as found interviews."""
    urls = util.read_json(_dismissed_path(), [])
    return set(urls) if isinstance(urls, list) else set()


def dismiss(url):
    urls = dismissed()
    urls.add(url)
    util.write_json(_dismissed_path(), sorted(urls), indent=1)


def scout_packet():
    """Paste-mode version of the scout for the Claude Project (turn web search on there)."""
    return (SCOUT_PROMPT.format(today=dt.date.today().isoformat())
            + "\n\nInstead of a plain list, reply with ONE ```json block matching this schema and nothing else:\n"
            + json.dumps(TOPICS_SCHEMA, indent=1))


def save_pasted_topics(cfg, text):
    m = re.search(r"```(?:json)?\s*(\{.*\})\s*```", text, re.S)
    raw = m.group(1) if m else text[text.find("{"):]
    obj, _ = json.JSONDecoder().raw_decode(raw.strip())
    obj["fetched_at"] = dt.datetime.now().isoformat(timespec="seconds")
    util.write_json(news_path(cfg), obj, indent=2)
    return obj
