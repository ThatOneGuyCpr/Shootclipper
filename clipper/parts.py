"""Long stories as two posts: Part 1 stops at a pause around the middle, Part 2 picks up there.

The two are ordinary clips that know about each other (part 1 or 2, same part_group), so each
can be trimmed, rendered and scheduled on its own. Scheduling keeps Part 2 right after Part 1.

Their 2K footage works one of two ways (own_match, the same on both parts):
  0  one match runs across both: Part 1 shows the stretch before Part 2's, and the finish
     lands at the end of Part 2. Both use the same capture.
  1  a match each: every part has its own capture and its own finish, never the other's.
"""
import json
import re
from pathlib import Path

from . import db, gameplay, render, transcribe

SPLITTABLE = ("suggested", "approved", "needs_2k", "rendered")
WAITING = ("suggested", "approved", "needs_2k")         # not rendered yet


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
                   gameplay=clip.get("gameplay") or "", gameplay_pinned=clip.get("gameplay_pinned") or 0, own_match=0,
                   show_hook=clip.get("show_hook") or 0)
    db.update_clip(clip["id"], part=1, part_group=clip["id"], own_match=0, status=status, title=f"{title} (Part 1)",
                   end=at[0], caption=f"Part 1: {caption}" if caption else "Part 1")
    if cfg.get("part_matches") == "each":
        set_matches(cfg, db.get_clip(clip["id"]), True)
    return clip["id"], second


def join(clip):
    """Undo a split: Part 1 becomes the whole story again and Part 2 goes. Works from either part,
    and if Part 2 was rejected meanwhile its stretch still comes back. Returns (the clip's id, the
    rendered parts whose videos are now out of date)."""
    if not clip.get("part"):
        raise ValueError("This clip isn't split.")
    both = sorted((c for c in db.list_clips(clip["interview_id"]) if c.get("part_group") == clip["part_group"] and c.get("part")),
                  key=lambda c: c["part"])
    for c in both:
        if c["status"] in ("scheduled", "posted"):
            raise ValueError(f"Part {c['part']} is already {c['status']}." + (
                " Take it off the schedule in Post first." if c["status"] == "scheduled" else " The two can't be joined any more."))
    keep, drop = both[0], both[1:]
    tag = f" *\\(Part {keep['part']}\\)$"
    caption = re.sub(rf"^Part {keep['part']}(: *|$)", "", (keep.get("caption") or "").strip())
    waiting = [c["status"] for c in both if c["status"] in WAITING]
    status = "suggested" if len(waiting) < len(both) else keep["status"]
    db.update_clip(keep["id"], start=min(c["start"] for c in both), end=max(c["end"] for c in both),
                   title=re.sub(tag, "", keep["title"]), caption=caption, status=status, part=0, part_group=0, own_match=0,
                   gameplay=next((c["gameplay"] for c in both if c.get("gameplay")), ""),
                   output_path="", made_with="")
    for c in drop:
        db.delete_clip(c["id"])
    return keep["id"], [c for c in both if c.get("output_path")]


def partner(clip):
    if not clip.get("part"):
        return None
    return next((c for c in db.list_clips(clip["interview_id"])
                 if c.get("part_group") == clip["part_group"] and c["id"] != clip["id"]
                 and c["status"] != "rejected"), None)


def seconds_after(clip):
    """For Part 1 of a shared match, how long Part 2 runs: it leaves the end of the match for Part 2."""
    other = partner(clip) if clip.get("part") == 1 and not clip.get("own_match") else None
    if not other or (clip.get("gameplay") and other.get("gameplay")
                     and not gameplay.same_file(clip["gameplay"], other["gameplay"])):
        return 0.0
    return other["end"] - other["start"]


def _exists(path):
    return bool(path) and Path(path).exists()


def off_limits(cfg, clip):
    """With a match each: the capture the other part uses (or is about to), or ''."""
    other = partner(clip) if clip.get("own_match") else None
    if not other:
        return ""
    if other["status"] not in WAITING and other["framing"] != "split":
        return ""                       # it went out without 2K
    if _exists(other.get("gameplay")):
        return other["gameplay"]
    # Neither has one yet: Part 1 gets first pick.
    return gameplay.pick(cfg.get("gameplay_dir", ""), other) if clip["part"] == 2 else ""


def refused(clip):
    """Captures you took off this clip: they aren't matched to it again by name."""
    try:
        got = json.loads(clip.get("not_captures") or "[]")
    except ValueError:
        return []
    return [str(p) for p in got] if isinstance(got, list) else []


def avoid(cfg, clip):
    """Every capture this clip shouldn't get on its own."""
    return [p for p in [off_limits(cfg, clip), *refused(clip)] if p]


def pick(cfg, clip):
    """gameplay.pick for any clip, keeping a story's two parts on one match or on two."""
    folder = cfg.get("gameplay_dir", "")
    other = partner(clip)
    if other and not clip.get("own_match"):
        no = refused(clip)
        if _exists(other.get("gameplay")) and not any(gameplay.same_file(other["gameplay"], p) for p in no):
            return other["gameplay"]
        return gameplay.pick(folder, dict(clip, id=clip["part_group"]), avoid=no)      # the same choice for both
    return gameplay.pick(folder, clip, avoid=avoid(cfg, clip))


def update(clip_id, **fields):
    """Set a clip's capture or matchup. Parts that share a match change together. If the other one
    is already rendered with a different capture, they no longer share: it's a match each.
    Choosing a capture you'd taken off the clip before puts it back in the running."""
    if fields.get("gameplay") and "not_captures" not in fields:
        was = refused(db.get_clip(clip_id))
        left = [p for p in was if not gameplay.same_file(p, fields["gameplay"])]
        if left != was:
            fields["not_captures"] = json.dumps(left)
    db.update_clip(clip_id, **fields)
    clip = db.get_clip(clip_id)
    other = partner(clip)
    if not other or clip.get("own_match"):
        return
    if other["status"] in WAITING:
        db.update_clip(other["id"], **fields)
    elif fields.get("gameplay") and other.get("gameplay") \
            and not gameplay.same_file(fields["gameplay"], other["gameplay"]):
        for c in (clip, other):
            db.update_clip(c["id"], own_match=1)


def set_matches(cfg, clip, each):
    """Switch a story between one match across both parts and a match each. Returns the parts
    (1, 2) whose finished video was made the other way and needs rendering again."""
    other = partner(clip)
    if not other:
        raise ValueError("The other part was removed, so there's only one clip here.")
    first, second = (clip, other) if clip["part"] == 1 else (other, clip)
    was = {c["part"]: (c.get("gameplay") or "") for c in (first, second)}
    for c in (first, second):
        db.update_clip(c["id"], own_match=int(bool(each)))
    if each:
        # The shared match's finish is on Part 2. If that's rendered already it's still good, so
        # Part 1 takes the new match; otherwise Part 2 does.
        moves, stays = (first, second) if second["status"] not in WAITING else (second, first)
        if not _exists(moves.get("gameplay")) or gameplay.same_file(moves["gameplay"], stays.get("gameplay")):
            db.update_clip(moves["id"], gameplay="", gameplay_pinned=0)
            db.update_clip(moves["id"], gameplay=pick(cfg, db.get_clip(moves["id"])))
    else:
        keep = clip if _exists(clip.get("gameplay")) or not _exists(other.get("gameplay")) else other
        for c in (first, second):
            db.update_clip(c["id"], gameplay=keep.get("gameplay") or "", gameplay_hint=keep.get("gameplay_hint") or "",
                           gameplay_pinned=keep.get("gameplay_pinned") or 0)
    now = {n: db.get_clip(c["id"])["gameplay"] or "" for n, c in ((1, first), (2, second))}
    return [c["part"] for c in (first, second) if c["status"] in ("rendered", "scheduled")
            and c["framing"] == "split" and (c["part"] == 1 or now[2] != was[2])]
