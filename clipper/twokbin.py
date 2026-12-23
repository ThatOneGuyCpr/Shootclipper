"""The 2K bin: clips waiting for you to record their WWE 2K match.

When Make clips picks a clip that should have 2K footage above it and none of your
captures match, the clip waits here (status "needs_2k") instead of going out without it.
The bin groups clips by matchup, so you see "Hulk Hogan vs Jesse Ventura" once with
every clip that needs it. Recording that match and attaching it (or just saving it in
your 2K folder under a matching name) lets the clips render.
"""
import os
import re
import shutil
from pathlib import Path

from . import db, gameplay, parts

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
            for c in g["clips"]:
                if c.get("gameplay") != capture:
                    db.update_clip(c["id"], gameplay=capture)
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
        db.update_clip(int(cid), status="suggested", gameplay="")


def set_matchup(clip_ids, text):
    """Change who the match should be between ("Hogan vs Ventura", or one name)."""
    who = [p.strip() for p in re.split(r"\s+(?:vs\.?|v\.?|versus|and|&)\s+|,", text or "", flags=re.I) if p.strip()]
    if not who:
        raise ValueError("Type the matchup, like “Hulk Hogan vs Jesse Ventura”.")
    for cid in clip_ids:
        parts.update(int(cid), gameplay_hint=", ".join(who[:2]), gameplay="", gameplay_pinned=0)
    return " vs ".join(who[:2]) if len(who) > 1 else f"{who[0]} vs anyone"


def attach(cfg, clip_ids, path, log=None):
    """Use this capture for these clips. A file from outside your 2K folder is copied in,
    named after the matchup, so future clips with the same matchup find it on their own.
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
        parts.update(int(cid), gameplay=str(use))
    return str(use)


def ready(cfg):
    """Bin clips whose capture now exists (attached, or saved in the 2K folder since)."""
    out = []
    for g in groups(cfg):
        if g["capture"]:
            out += [c["id"] for c in g["clips"]]
    return out
