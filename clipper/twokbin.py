"""The 2K bin: clips waiting for you to record their WWE 2K match.

When Make clips picks a clip that should have 2K footage above it and none of your
captures match, the clip waits here (status "needs_2k") instead of going out without it.
The bin groups clips by matchup, so you see "Hulk Hogan vs Jesse Ventura" once with
every clip that needs it. Recording that match and attaching it (or just saving it in
your 2K folder under a matching name) lets the clips render.
"""
import json
import os
import re
import shutil
import time
from pathlib import Path

from . import applog, db, gameplay, parts

STATUS = "needs_2k"


def names(clip):
    """Who should be in the match: Claude's two picks, else the speaker."""
    return gameplay.matchup_names(clip)


def matchup(clip):
    n = names(clip)
    if len(n) >= 2:
        return f"{n[0]} vs {n[1]}"
    return f"{n[0]} vs anyone" if n else "Any matchup"


def file_name(label):
    """A capture name that matches these clips by itself next time."""
    safe = re.sub(r'[<>:"/\\|?*]+', "", label.replace(" vs anyone", "")).strip()
    return (safe or "2K capture") + ".mp4"


def _key(clip):
    if clip.get("own_match") and parts.partner(clip):
        return ("part", clip["id"])         # needs a match of its own, so it gets its own card
    return frozenset(re.sub(r"[^a-z0-9]+", " ", n.lower()).strip() for n in names(clip)) or frozenset({"?"})


def clips():
    return db.list_clips(statuses=[STATUS])


def capture_for(cfg, clip):
    """An attached capture that still exists, or the best match in the 2K folder, or ''."""
    attached = clip.get("gameplay") or ""
    if attached and Path(attached).exists():
        return attached
    return parts.pick(cfg, clip)


def _part_card(g):
    """(this part, the other one) when the card is for one part's own match."""
    c = g["clips"][0]
    other = parts.partner(c) if c.get("own_match") else None
    return (c, other) if other else (None, None)


def _new_name(cfg, g):
    """What to call the recording. The two parts can be the same two wrestlers, so number them."""
    name = file_name(g["matchup"])
    c, other = _part_card(g)
    if c and set(names(c)) == set(names(other)):
        folder, stem, n = Path(cfg.get("gameplay_dir") or "."), Path(name).stem, 2
        if c["part"] == 2 or (folder / name).exists():
            while (folder / f"{stem} {n}.mp4").exists():
                n += 1
            name = f"{stem} {n}.mp4"
    return name


def _note(g):
    c, other = _part_card(g)
    return f"Part {c['part']} has its own match. Record a different one from Part {other['part']}'s." if c else ""


def groups(cfg):
    """Bin clips grouped by matchup, each with the capture that will be used (if any)."""
    speed = float(cfg.get("gameplay_speed", 2.0) or 2.0)
    out = {}
    for c in sorted(clips(), key=lambda c: c.get("part") == 2):       # Part 1 gets first pick of captures
        g = out.setdefault(_key(c), {"matchup": matchup(c), "names": names(c), "clips": []})
        g["clips"].append(c)
    result = []
    for g in out.values():
        capture = ""
        for c in g["clips"]:
            capture = capture_for(cfg, c)
            if capture:
                break
        if capture:      # one capture serves the whole matchup
            chosen = int(any(c.get("gameplay_pinned") and c.get("gameplay") == capture for c in g["clips"]))
            for c in g["clips"]:
                if c.get("gameplay") != capture:
                    db.update_clip(c["id"], gameplay=capture, gameplay_pinned=chosen)
        longest = max(c["end"] - c["start"] + parts.seconds_after(c) for c in g["clips"])
        result.append({
            "matchup": g["matchup"], "names": g["names"], "file_name": _new_name(cfg, g), "note": _note(g),
            "capture": capture, "capture_name": Path(capture).name if capture else "",
            "need_seconds": round(longest * speed), "speed": speed,
            "clips": [{"id": c["id"], "title": c["title"], "interview": c["interview_title"],
                       "length": c["end"] - c["start"], "rating": c["rating"]} for c in g["clips"]],
        })
    # Matchups with the most (and best) clips waiting come first.
    result.sort(key=lambda g: (-len(g["clips"]), -max(c["rating"] for c in g["clips"])))
    return result


def add(clip_ids):
    for cid in clip_ids:
        db.update_clip(int(cid), status=STATUS, framing="split")


def take_out(clip_ids):
    """Back to Review as an ordinary suggestion."""
    for cid in clip_ids:
        db.update_clip(int(cid), status="suggested", gameplay="", gameplay_pinned=0)


def _who(text):
    who = [p.strip() for p in re.split(r"\s+(?:vs\.?|v\.?|versus|and|&)\s+|,", text or "", flags=re.I) if p.strip()]
    if not who:
        raise ValueError("Type the matchup, like “Hulk Hogan vs Jesse Ventura”.")
    return who


def set_matchup(clip_ids, text):
    """Change who the match should be between ("Hogan vs Ventura", or one name)."""
    who = _who(text)
    for cid in clip_ids:
        parts.update(int(cid), gameplay_hint=", ".join(who[:2]), gameplay="", gameplay_pinned=0)
    return " vs ".join(who[:2]) if len(who) > 1 else f"{who[0]} vs anyone"


def attach(cfg, clip_ids, path, log=None):
    """Use this capture for these clips. A file from outside your 2K folder is copied in,
    named after the matchup, so future clips with the same matchup find it on their own.
    You said this is their match, so its name is never held against it.
    Returns the path the clips now use."""
    src = Path(path)
    if not src.is_file():
        raise ValueError("That file doesn't exist.")
    folder = cfg.get("gameplay_dir") or ""
    use = src
    if folder and Path(folder).is_dir():
        try:
            src.resolve().relative_to(Path(folder).resolve())
            inside = True
        except ValueError:
            inside = False
        if not inside:
            first = db.get_clip(int(clip_ids[0]))
            base = Path(file_name(matchup(first))).stem
            dst = Path(folder) / f"{base}{src.suffix.lower()}"
            n = 2
            while dst.exists():
                dst = Path(folder) / f"{base} {n}{src.suffix.lower()}"
                n += 1
            if log:
                log(f"   adding {src.name} to your 2K folder as {dst.name}…")
            try:
                os.link(src, dst)        # same drive: instant, and takes no extra space
            except OSError:
                shutil.copy2(src, dst)
            use = dst
    for cid in clip_ids:
        db.update_clip(int(cid), framing="split")
        parts.update(int(cid), gameplay=str(use), gameplay_pinned=1)
    return str(use)


REMUX_WAIT = 1.5        # seconds OBS gets to start its own .mp4 copy, if it's set to make one


def _rename(src, folder, label, limit):
    """Rename src after the matchup, waiting for whatever still has it open. None if it can't be."""
    end = time.monotonic() + limit
    while True:
        dst = _free_name(folder, label, src.suffix.lower(), but=src)
        try:
            if dst != src:
                src.rename(dst)
            return dst
        except OSError:
            if time.monotonic() > end:
                return None
            time.sleep(0.5)


def name_recording(cfg, label, path, log=None):
    """OBS names its files by date. One saved straight into your 2K folder gets the matchup's name
    instead. (From any other folder, attach() makes a named copy and OBS's file is left alone.)
    Returns the path to use."""
    src, folder = Path(path), cfg.get("gameplay_dir") or ""
    if not src.is_file() or (folder and Path(folder).is_dir()
                             and Path(folder).resolve() not in src.resolve().parents):
        return str(src)
    limit = 10
    if src.suffix.lower() != ".mp4":
        time.sleep(REMUX_WAIT)
        copy = src.with_suffix(".mp4")          # "Automatically remux to mp4" is on: use the finished copy
        if copy.exists():
            done = _rename(copy, src.parent, label, 180)
            if done:
                return str(done)
    done = _rename(src, src.parent, label, limit)
    if not done and log:
        log(f"   {src.name} is open in another app, so it keeps that name. It's still used for {label}.")
    return str(done or src)


def trust_recordings(cfg):
    """Recordings made or attached from the bin before they were named after the matchup were later
    called the wrong match, because of OBS's date names. The log says which ones they were."""
    made, put = set(), set()
    for f in (applog.path().with_suffix(".log.1"), applog.path()):
        try:
            text = f.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        made |= set(re.findall(r"✓ Recorded (.+) \([\d:.]+\) and attached (.+)$", text, re.M))
        put |= set(re.findall(r"✓ Attached (.+) to \d+ clips?$", text, re.M))
    n = 0
    for c in db.list_clips():
        name = Path(c.get("gameplay") or "").name
        if name and not c.get("gameplay_pinned") and ((matchup(c), name) in made or name in put) \
                and not gameplay.fits(cfg.get("gameplay_dir") or "", c, c["gameplay"]):
            db.update_clip(c["id"], gameplay_pinned=1)
            n += 1
    return n


def _free_name(folder, label, suffix, but=None):
    """A path in the folder named after the matchup, numbered if that's taken."""
    stem, n = Path(file_name(label)).stem, 2
    dst = Path(folder) / f"{stem}{suffix}"
    while dst.exists() and not gameplay.same_file(dst, but):
        dst = Path(folder) / f"{stem} {n}{suffix}"
        n += 1
    return dst


def _renamed(old, new, wrong_for):
    """Point finished clips (and ones where you chose the file) at a capture's new name, without
    making them look changed. Clips with the matchup it turned out not to be lose its blessing."""
    for c in db.list_clips():
        fields = {}
        if gameplay.same_file(c.get("gameplay"), old):
            # Matched by the old, wrong name and not rendered yet: it needs a fresh match.
            if set(names(c)) == wrong_for:
                fields["gameplay_pinned"] = 0
            by_name = c["status"] in parts.WAITING and not fields.get("gameplay_pinned", c.get("gameplay_pinned"))
            fields["gameplay"] = "" if by_name else str(new)
        try:
            made = json.loads(c.get("made_with") or "{}")
        except ValueError:
            made = {}
        if fields and made.get("2K match") == Path(old).name:
            fields["made_with"] = json.dumps({**made, "2K match": Path(new).name})
        if fields:
            db.update_clip(c["id"], **fields)


def unmatch(cfg, clip_ids, to_ids=None, names_text=""):
    """Take the wrong recording off these clips, for good: it isn't matched to them by name again.
    If you say what it really is (another matchup's clips, or who's in it), the file in your 2K
    folder is renamed to suit, so it's found for that matchup and not this one.
    Returns (the old file name, the new one)."""
    clip_ids = [int(i) for i in clip_ids]
    path = next((p for p in (capture_for(cfg, db.get_clip(i)) for i in clip_ids) if p), "")
    if not path:
        raise ValueError("There's no recording on this matchup.")
    old = new = Path(path)
    to = [int(i) for i in to_ids or [] if (db.get_clip(int(i)) or {}).get("status") == STATUS and int(i) not in clip_ids]
    if to_ids and not to:
        raise ValueError("Those clips aren't in the 2K bin any more.")
    label = ""
    if to:
        label = matchup(db.get_clip(to[0]))
    elif names_text.strip():
        who = _who(names_text)
        label = " vs ".join(who[:2])
    folder = cfg.get("gameplay_dir") or ""
    inside = bool(folder) and Path(folder).is_dir() and Path(folder).resolve() in old.resolve().parents
    if label and inside:
        dst = _free_name(folder, label, old.suffix, but=old)
        if dst != old:
            try:
                old.rename(dst)
            except OSError as e:
                raise RuntimeError(f"Couldn't rename {old.name}. Is it open in another app? ({e.strerror})") from e
            new = dst
            _renamed(old, new, set(names(db.get_clip(clip_ids[0]))))
    for cid in clip_ids:
        no = [p for p in parts.refused(db.get_clip(cid)) if not gameplay.same_file(p, new)]
        parts.update(cid, gameplay="", gameplay_pinned=0, not_captures=json.dumps([*no, str(new)]))
    for cid in to:
        parts.update(cid, gameplay=str(new), gameplay_pinned=1)
    return old.name, new.name


def ready(cfg):
    """Bin clips whose capture now exists (attached, or saved in the 2K folder since)."""
    out = []
    for g in groups(cfg):
        if g["capture"]:
            out += [c["id"] for c in g["clips"]]
    return out
