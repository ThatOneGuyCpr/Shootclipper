"""The posting desk: the week's clips lined up for one upload session on TikTok's site.

A clip goes: rendered -> scheduled (it has a slot here) -> uploaded (it's in TikTok's own
scheduler) -> posted (its slot has passed). The last step happens by itself.
"""
import datetime as dt

from . import db, parts

UPLOAD_URL = "https://www.tiktok.com/tiktokstudio/upload"
CAPTION_LIMIT = 2200


def label(at):
    return at.strftime("%a %b %d %I:%M %p")


def _when(clip):
    try:
        return dt.datetime.fromisoformat(clip.get("scheduled_at") or "")
    except ValueError:
        return None


def settle(now=None):
    """Clips sitting in TikTok's scheduler become posted once their time passes."""
    now = now or dt.datetime.now()
    n = 0
    for c in db.list_clips(statuses=["scheduled"]):
        at = _when(c)
        if c.get("uploaded_at") and at and at <= now:
            db.update_clip(c["id"], status="posted", posted_at=at.isoformat(timespec="minutes"))
            n += 1
    return n


def open_slots(cfg, now=None, days=7):
    """Free posting times in the next `days` days. A day with a clip already going out is full, even
    if that clip's time was moved or the usual posting time has changed since."""
    now = now or dt.datetime.now()
    want = cfg.get("post_days", [0, 2, 4])
    hh, mm = map(int, str(cfg.get("post_time", "19:30")).split(":"))
    taken = db.taken_days()
    out = []
    for i in range(days + 1):
        at = (now + dt.timedelta(days=i)).replace(hour=hh, minute=mm, second=0, microsecond=0)
        if at.weekday() in want and now < at <= now + dt.timedelta(days=days) and at.date().isoformat() not in taken:
            out.append(at)
    return out


def give_slot(cid, at):
    db.update_clip(int(cid), status="scheduled", scheduled_for=label(at),
                   scheduled_at=at.isoformat(timespec="minutes"), reminded=0, uploaded_at="")


def after(clip):
    """Part 2 can't go out before this: Part 1's time. None for everything else."""
    first = parts.partner(clip) if clip.get("part") == 2 else None
    return _when(first) if first else None


def _in_order(clip, at):
    """Raise if this time would put Part 2 ahead of Part 1."""
    other = parts.partner(clip)
    when = _when(other) if other and other["status"] in ("scheduled", "posted") else None
    if not when:
        return
    if clip["part"] == 1 and at >= when:
        raise ValueError(f"Part 2 goes out {label(when)}, so Part 1 has to be earlier. Move Part 2 first.")
    if clip["part"] == 2 and at <= when:
        raise ValueError(f"Part 1 goes out {label(when)}, so Part 2 has to be later.")


def schedule(cfg, cid, now=None):
    """Give one clip the next free slot, keeping Part 1 ahead of Part 2. Returns the time."""
    now = now or dt.datetime.now()
    clip = db.get_clip(int(cid))
    other = parts.partner(clip)
    if clip.get("part") == 2 and other and other["status"] not in ("scheduled", "posted"):
        raise ValueError("Give Part 1 its time first, so the two go out in order.")
    slots = [s for s in open_slots(cfg, now, days=120) if s > (after(clip) or now)]
    if not slots:
        raise RuntimeError("No free posting slot. Pick posting days in Settings > Posting and files.")
    at = slots[0]
    then = _when(other) if clip.get("part") == 1 and other and other["status"] == "scheduled" else None
    if then and at >= then and then > now and not other.get("uploaded_at"):
        give_slot(other["id"], at)          # Part 1 takes Part 2's place and Part 2 moves back
        at = then
    give_slot(clip["id"], at)
    return at


def _part_ready(clip, at):
    if clip.get("part") != 2:
        return True
    first = parts.partner(clip)
    if not first:
        return True                       # Part 1 was rejected or deleted
    when = _when(first)
    return first["status"] in ("scheduled", "posted") and (not when or when < at)


def fill(cfg, now=None):
    """Give this week's open slots to finished clips, best first, without putting the same
    wrestler in two slots in a row when there's a choice. Returns how many were placed."""
    slots = open_slots(cfg, now)
    pool = sorted(db.list_clips(statuses=["rendered"]), key=lambda c: (-c["rating"], c["id"]))
    booked = sorted((c for c in db.list_clips(statuses=["scheduled", "posted"]) if _when(c)), key=_when)
    n, then = 0, None
    for at in slots:
        ready = [c for c in pool if _part_ready(c, at)]
        if not ready:
            continue
        near = {(c.get("speaker") or "").lower() for c in
                ([c for c in booked if _when(c) < at][-1:] + [c for c in booked if _when(c) > at][:1])} - {""}
        # Part 2 follows Part 1 straight away. Otherwise a different wrestler from the slots around it.
        pick = next((c for c in ready if then and c.get("part_group") == then), None) \
            or next((c for c in ready if (c.get("speaker") or "").lower() not in near), ready[0])
        then = pick["part_group"] if pick.get("part") == 1 else None
        pool.remove(pick)
        give_slot(pick["id"], at)
        booked = sorted(booked + [db.get_clip(pick["id"])], key=_when)
        n += 1
    return n


def queue():
    """Scheduled clips in slot order: the ones still to upload, then the ones already on TikTok."""
    clips = db.list_clips(statuses=["scheduled"])
    clips.sort(key=lambda c: (bool(c.get("uploaded_at")), c.get("scheduled_at") or "~"))
    return clips


def move(cid, text, now=None):
    """Change a clip's time ("2026-12-28T19:30"). Returns the new label."""
    try:
        at = dt.datetime.fromisoformat(str(text)).replace(tzinfo=None, second=0, microsecond=0)
    except ValueError:
        raise ValueError("Pick a date and time.")
    if at <= (now or dt.datetime.now()):
        raise ValueError("That time has already passed.")
    other = next((c for c in db.list_clips(statuses=["scheduled"])
                  if c["id"] != int(cid) and c["scheduled_for"] == label(at)), None)
    if other:
        raise ValueError(f"“{other['title']}” already has that time.")
    _in_order(db.get_clip(int(cid)), at)
    give_slot(cid, at)
    return label(at)
