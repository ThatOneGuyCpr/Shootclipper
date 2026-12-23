"""Long stories as two posts: Part 1 stops at a pause around the middle, Part 2 picks up there.

The two are ordinary clips that know about each other (part 1 or 2, same part_group), so each
can be trimmed, rendered and scheduled on its own. Scheduling keeps Part 2 right after Part 1.
"""
from . import db, render, transcribe

SPLITTABLE = ("suggested", "approved", "needs_2k", "rendered")


def shortest(cfg):
    return render.MINUTE + 0.5 if cfg.get("minute_rule", True) else 10.0


def cut_point(data, start, end, least, near=None):
    """A pause between two sentences, close to `near` (the middle unless given), leaving at
    least `least` seconds on both sides. Returns (end of part 1, start of part 2) or None."""
    words = [w for w in transcribe.all_words(data) if w["s"] >= start - 0.05 and w["e"] <= end + 0.3]
    near = (start + end) / 2 if near is None else near
    best, score = None, None
    for a, b in zip(words, words[1:]):
        if a["e"] - start < least or end - b["s"] < least:
            continue
        gap = b["s"] - a["e"]
        # A sentence end or a real pause is worth several seconds of distance from the target.
        s = abs(a["e"] - near) - (12 if a["w"].rstrip("\"'”’").endswith((".", "?", "!")) else 0) \
            - min(8.0, gap * 8)
        if score is None or s < score:
            best, score = (min(a["e"] + 0.15, b["s"]), max(b["s"] - 0.1, a["e"])), s
    return best


def split(cfg, clip, data, near=None):
    """Turn one clip into two. Returns (part 1 id, part 2 id)."""
    if clip.get("part"):
        raise ValueError("This clip is already one of two parts.")
    if clip["status"] not in SPLITTABLE:
        raise ValueError(f"This clip is already {clip['status']}, so it can't be split.")
    least = shortest(cfg)
    at = cut_point(data or {"segments": []}, clip["start"], clip["end"], least, near)
    if not at:
        need = int(2 * least + 2)
        raise ValueError(f"Two parts need about {need // 60}:{need % 60:02d} in total, with a pause near the "
                         "middle. Drag the clip's ends further out first.")
    title, caption = clip["title"], (clip.get("caption") or "").strip()
    row = {k: clip.get(k) for k in ("hook", "context_card", "hashtags", "crossover", "why", "series", "framing",
                                    "speaker", "repeat_of", "rating")}
    row.update(title=f"{title} (Part 2)", start=at[1], end=clip["end"], context_card="",
               caption=f"Part 2: {caption}" if caption else "Part 2",
               gameplay_wrestlers=[n for n in (clip.get("gameplay_hint") or "").split(", ") if n])
    second = db.add_clips(clip["interview_id"], [row])[0]
    status = "suggested" if clip["status"] == "rendered" else clip["status"]
    db.update_clip(second, part=2, part_group=clip["id"], status=status, flags=clip.get("flags") or "[]",
                   gameplay=clip.get("gameplay") or "", gameplay_pinned=clip.get("gameplay_pinned") or 0,
                   show_hook=clip.get("show_hook") or 0)
    db.update_clip(clip["id"], part=1, part_group=clip["id"], status=status, title=f"{title} (Part 1)",
                   end=at[0], caption=f"Part 1: {caption}" if caption else "Part 1")
    return clip["id"], second


def partner(clip):
    if not clip.get("part"):
        return None
    return next((c for c in db.list_clips(clip["interview_id"])
                 if c.get("part_group") == clip["part_group"] and c["id"] != clip["id"]
                 and c["status"] != "rejected"), None)


def seconds_after(clip):
    """For Part 1, how long Part 2 runs: its 2K footage leaves the end of the match for Part 2."""
    other = partner(clip) if clip.get("part") == 1 else None
    return other["end"] - other["start"] if other else 0.0
