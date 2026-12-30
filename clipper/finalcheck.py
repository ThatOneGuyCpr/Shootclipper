"""A last look at a finished video before it goes to TikTok, where a scheduled post can't be
edited, only deleted and uploaded again.

Everything but the spelling check is local and free. Spelling uses the small model once per
version of the caption and costs a fraction of a cent.
"""
import re
import subprocess
from pathlib import Path

from . import config, db, gameplay, jobs, llm, models, pipeline, posting, proof, render, transcribe, util

SCHEMA = {
    "type": "object",
    "properties": {"problems": {"type": "array", "items": {
        "type": "object",
        "properties": {
            "where": {"type": "string", "enum": ["post caption", "on-screen captions", "opening text"]},
            "wrong": {"type": "string", "description": "the exact words as written"},
            "right": {"type": "string", "description": "what they should be"},
        }, "required": ["where", "wrong", "right"]}}},
    "required": ["problems"],
}
PROMPT = """Check the text of a wrestling TikTok for spelling mistakes before it is posted.

Only report clear mistakes: a misspelled word, a wrestler's or show's name spelled wrong, or a
word speech recognition obviously misheard. The on-screen captions are transcribed speech, so
leave grammar, slang, false starts, missing punctuation, lower case and f**k style masking alone.
Hashtags run words together on purpose. If you aren't sure, leave it out. An empty list is normal.

Correct spellings of names: {names}

Post caption: {caption}

Opening text: {hook}

On-screen captions: {spoken}"""


def _cache_path():
    return config.APP_DIR / "finalcheck.json"


def scan(path):
    """Decode the whole video once. Returns black stretches, silent stretches and loudness."""
    p = subprocess.run(["ffmpeg", "-hide_banner", "-nostats", "-i", str(path),
                        "-vf", "scale=270:-2,blackdetect=d=0.4:pix_th=0.08",
                        "-af", "silencedetect=n=-45dB:d=2.5,volumedetect", "-f", "null", "-"],
                       capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=300,
                       creationflags=util.NO_WINDOW)
    if p.returncode != 0:
        raise RuntimeError("ffmpeg couldn't play the video through")
    err = p.stderr
    black = [(float(a), float(b)) for a, b in re.findall(r"black_start:([\d.]+) black_end:([\d.]+)", err)]
    starts = [max(0.0, float(x)) for x in re.findall(r"silence_start: (-?[\d.]+)", err)]
    ends = [float(x) for x in re.findall(r"silence_end: ([\d.]+)", err)]
    quiet = [(a, ends[i] if i < len(ends) else None) for i, a in enumerate(starts)]
    m = re.search(r"mean_volume: (-?[\d.]+) dB", err)
    return {"black": black, "quiet": quiet, "volume": float(m.group(1)) if m else None}


def _video(cfg, clip):
    path = Path(clip.get("output_path") or "")
    if not clip.get("output_path") or not path.exists():
        return [("bad", "The video file is missing. Render it again.")]
    try:
        info = util.probe(path)
        found = scan(path)
    except Exception:
        return [("bad", "The video doesn't play all the way through. Render it again.")]
    out = []
    dur = info["duration"]
    if (info["width"], info["height"]) != (1080, 1920):
        out.append(("bad", f"The video is {info['width']}x{info['height']}, not 1080x1920."))
    if cfg.get("minute_rule", True) and dur < 60.5:
        out.append(("warn", f"It runs {util.ts(dur)}. TikTok only pays for videos over a minute."))
    for a, b in found["black"][:3]:
        out.append(("warn", f"The screen is black for {b - a:.1f} seconds at {util.ts(a)}."))
    if found["volume"] is None or found["volume"] < -70:
        out.append(("bad", "The video has no sound."))
    else:
        for a, b in found["quiet"][:3]:
            out.append(("warn", f"Silent for {(b or dur) - a:.0f} seconds at {util.ts(a)}."))
        if found["volume"] < -32:
            out.append(("warn", "The sound is very quiet."))
    return out


def _post(cfg, clip):
    out = []
    text = render.post_text(clip)
    if not (clip.get("caption") or "").strip():
        out.append(("warn", "There's no post caption."))
    if len(text) > posting.CAPTION_LIMIT:
        out.append(("bad", f"The caption is {len(text):,} characters. TikTok's limit is {posting.CAPTION_LIMIT:,}."))
    if clip.get("framing") == "split" and clip.get("gameplay") and not clip.get("gameplay_pinned") \
            and not gameplay.fits(cfg.get("gameplay_dir", ""), clip, clip["gameplay"]):
        out.append(("bad", f"The 2K footage ({Path(clip['gameplay']).name}) doesn't match this clip's matchup."))
    late = pipeline.changed_since_render(cfg, clip)
    if late:
        out.append(("bad", f"You changed the {' and the '.join(late)} after this was rendered, so the video still has the "
                           "old version. Render it again."))
    if clip.get("repeat_of"):
        o = db.get_clip(clip["repeat_of"])
        if o and o["status"] in ("scheduled", "posted"):
            out.append(("warn", f"It tells the same story as “{o['title']}”, which is already {o['status']}."))
    return out


def _spelling(cfg, clip):
    if cfg.get("analysis_mode") != "api" or not config.get_api_key():
        return []
    iv = db.get_interview(clip["interview_id"])
    data = transcribe.load(iv["workdir"]) if iv and iv.get("workdir") else None
    spoken = " ".join(w["w"] for w in proof.clip_words(data, clip["start"], clip["end"])) if data else ""
    texts = {"post caption": render.post_text(clip), "on-screen captions": spoken,
             "opening text": (clip.get("hook") or "") if render.shows_hook(cfg, clip) else ""}
    model = models.small(cfg)
    result, responses = llm.structured(
        llm.client(), model=model, schema=SCHEMA, max_tokens=1500, messages=[{"role": "user", "content": PROMPT.format(
            names=", ".join(config.load_names()[:300]) or "(none)", caption=texts["post caption"] or "(none)",
            hook=texts["opening text"] or "(none)", spoken=spoken or "(none)")}])
    llm.spend("final check", model, responses)
    out = []
    for p in (result.get("problems") or [])[:6]:
        wrong, right, where = str(p.get("wrong", "")).strip(), str(p.get("right", "")).strip(), p.get("where")
        # Only things that are really in the text and really change it.
        if wrong and right and wrong != right and wrong.lower() in texts.get(where, "").lower():
            out.append({"level": "warn", "text": f"Possible typo in the {where}: “{wrong}” should be “{right}”.",
                        "where": where, "wrong": wrong, "right": right})
    return out


def _key(clip, late=()):
    p = Path(clip.get("output_path") or "")
    st = p.stat() if clip.get("output_path") and p.exists() else None
    return [st.st_mtime if st else 0, st.st_size if st else 0, render.post_text(clip), clip.get("hook") or "",
            clip.get("gameplay") or "", clip.get("gameplay_hint") or "", clip.get("repeat_of") or 0, list(late)]


def check(cfg, clip, force=False):
    """[{"level": "bad" | "warn", "text": ...}, ...]; empty means it looks ready."""
    saved = util.read_json(_cache_path(), {})
    key, cid = _key(clip, pipeline.changed_since_render(cfg, clip)), str(clip["id"])
    if not force and isinstance(saved.get(cid), dict) and saved[cid].get("key") == key:
        return saved[cid]["found"]
    found = [{"level": a, "text": b} for a, b in _video(cfg, clip) + _post(cfg, clip)]
    try:
        found += _spelling(cfg, clip)
    except jobs.Cancelled:
        raise
    except Exception as e:         # offline, no credit: say so, and look again next time
        return found + [{"level": "note", "text": f"Spelling wasn't checked ({str(e)[:120]})"}]
    live = {str(c["id"]) for c in db.list_clips(statuses=["rendered", "scheduled"])}
    saved = {k: v for k, v in util.read_json(_cache_path(), {}).items() if k in live}
    saved[cid] = {"key": key, "found": found}
    util.write_json(_cache_path(), saved, indent=1)
    return found
