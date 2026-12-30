"""The week ahead: every posting slot in the next seven days, what fills it, and what's in the way.

A slot is filled by a clip that already has that time, or else by the clip closest to being
finished: a rendered one, then one that only needs rendering, then one that needs its 2K match
recorded, then a suggestion to review. That's a plan, not a booking. Nothing is scheduled until
you press Fill, and Fill hands out rendered clips in this same order.
"""
import datetime as dt
from pathlib import Path

from . import db, parts, posting, render, twokbin

# Nearest to done first.
STAGES = ("finished", "render", "record", "review")


def _reviewable(cfg):
    """Suggestions worth planning around: on the Review screen, good, long enough, not a retelling."""
    shown = {i["id"] for i in db.list_interviews() if i["status"] in ("analyzed", "done")
             and not i.get("review_hidden") and i["source_path"] and Path(i["source_path"]).exists()}
    return [c for c in db.list_clips(statuses=["suggested"])
            if c["interview_id"] in shown and c["rating"] >= 3 and not c.get("repeat_of")
            and not render.too_short(cfg, c)]


def pool(cfg):
    """Clips that could fill a slot, as [(stage, clip, matchup or "")], nearest to done and best first."""
    out = [("finished", c, "") for c in db.list_clips(statuses=["rendered"]) if c.get("output_path")]
    by_id = {c["id"]: c for c in twokbin.clips()}
    for g in twokbin.groups(cfg):
        out += [("render" if g["capture"] else "record", by_id[c["id"]], g["matchup"]) for c in g["clips"]]
    out += [("render", c, "") for c in db.list_clips(statuses=["approved"])]
    out += [("review", c, "") for c in _reviewable(cfg)]
    out.sort(key=lambda r: (STAGES.index(r[0]), -r[1]["rating"], r[1]["id"]))
    return out


def _who(clip):
    return (clip.get("speaker") or "").lower()


def week(cfg, now=None):
    """{"slots": [...], "ready", "total", "todo": {...}} for the next seven days."""
    now = now or dt.datetime.now()
    end = now + dt.timedelta(days=7)
    booked, late = [], []
    for c in db.list_clips(statuses=["scheduled"]):
        at = posting._when(c)
        if at and now < at <= end:
            booked.append((at, "uploaded" if c.get("uploaded_at") else "ready", c, ""))
        elif at and at <= now and not c.get("uploaded_at"):
            late.append((at, "late", c, ""))
    rows, left, placed, then = list(booked), pool(cfg), {}, None
    for at, _, c, _ in booked:
        placed[c["id"]] = at

    def in_order(c, at):
        """Part 2 needs Part 1 to go out before it."""
        first = parts.partner(c) if c.get("part") == 2 else None
        if not first or first["status"] == "posted":
            return True
        when = placed.get(first["id"]) or posting._when(first)
        return bool(when and when < at)

    for at in posting.open_slots(cfg, now):
        ready = [r for r in left if in_order(r[1], at)]
        if not ready:
            rows.append((at, "empty", None, ""))
            then = None
            continue
        ready = [r for r in ready if then and r[1].get("part_group") == then] or \
                [r for r in ready if r[0] == ready[0][0]]            # only the nearest-to-done stage
        near = sorted((r for r in rows if r[2]), key=lambda r: r[0])
        near = {_who(r[2]) for r in ([r for r in near if r[0] < at][-1:] + [r for r in near if r[0] > at][:1])} - {""}
        pick = next((r for r in ready if _who(r[1]) not in near or r[1].get("part_group") == then and then), ready[0])
        left.remove(pick)
        placed[pick[1]["id"]] = at
        then = pick[1]["part_group"] if pick[1].get("part") == 1 else None
        rows.append((at, pick[0], pick[1], pick[2]))

    rows.sort(key=lambda r: r[0])
    stage = {s: [r for r in rows if r[1] == s] for s in (*STAGES, "ready", "uploaded", "empty")}
    return {
        "slots": sorted(late, key=lambda r: r[0]) + rows,
        "total": len(rows),
        "ready": sum(len(stage[s]) for s in ("uploaded", "ready", "finished")),
        "todo": {
            "late": len(late), "upload": len(stage["ready"]), "fill": len(stage["finished"]),
            "render": [r[2]["id"] for r in stage["render"]],
            "record": list(dict.fromkeys(r[3] for r in stage["record"])),
            "review": len(stage["review"]), "empty": len(stage["empty"]),
        },
    }
