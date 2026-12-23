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
    """Free posting times in the next `days` days."""
    now = now or dt.datetime.now()
    want = cfg.get("post_days", [0, 2, 4])
    hh, mm = map(int, str(cfg.get("post_time", "19:30")).split(":"))
    taken = db.taken_slots()
    out = []
    for i in range(days + 1):
        at = (now + dt.timedelta(days=i)).replace(hour=hh, minute=mm, second=0, microsecond=0)
        if at.weekday() in want and now < at <= now + dt.timedelta(days=days) and label(at) not in taken:
            out.append(at)
    return out


def give_slot(cid, at):
    db.update_clip(int(cid), status="scheduled", scheduled_for=label(at),
                   scheduled_at=at.isoformat(timespec="minutes"), reminded=0, uploaded_at="")


def after(clip):
    """Part 2 can't go out before this: Part 1's time. None for everything else."""
    first = parts.partner(clip) if clip.get("part") == 2 else None
    return _when(first) if first else None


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
    give_slot(cid, at)
    return label(at)
