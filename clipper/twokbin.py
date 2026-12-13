"""The 2K bin: clips waiting for you to record their WWE 2K match.

When Make clips picks a clip that should have 2K footage above it and none of your
captures match, the clip waits here (status "needs_2k") instead of going out without it.
The bin groups clips by matchup, so you see "Hulk Hogan vs Jesse Ventura" once with
every clip that needs it. Recording that match and attaching it (or just saving it in
your 2K folder under a matching name) lets the clips render.
"""
import re
import shutil
from pathlib import Path

from . import db, gameplay, transcribe

STATUS = "needs_2k"


def names(clip):
    """Who should be in the match: Claude's two picks, else the speaker."""
    out = [n.strip() for n in (clip.get("gameplay_hint") or "").split(",") if n.strip()]
    if not out and clip.get("speaker"):
        out = [clip["speaker"].strip()]
    return out[:2]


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
    return frozenset(re.sub(r"[^a-z0-9]+", " ", n.lower()).strip() for n in names(clip)) or frozenset({"?"})


def clips():
    return db.list_clips(statuses=[STATUS])


def capture_for(cfg, clip):
    """An attached capture that still exists, or the best match in the 2K folder, or ''."""
    attached = clip.get("gameplay") or ""
    if attached and Path(attached).exists():
        return attached
    want = names(clip)
    if want:
        return _capture_with(cfg.get("gameplay_dir", ""), want, clip)
    iv = db.get_interview(clip["interview_id"])
    data = transcribe.load(iv["workdir"]) if iv else None
    text = transcribe.text_between(data, clip["start"], clip["end"]) if data else ""
    return gameplay.pick(cfg.get("gameplay_dir", ""), clip, iv or {}, text)


def _capture_with(folder, want, clip):
    """A capture whose name has everyone in the bin's matchup. Looser matching (the speaker,
    anyone mentioned) would quietly render a different match than the one you were asked
    to record."""
    files = gameplay.library(folder)
    if not files:
        return ""
    from . import config
    aliases = config.load_aliases()
    root = Path(folder)
    keys = [gameplay.keys_for(n, aliases) for n in want]
    hits = sorted(f for f in files
                  if all(any(k in gameplay._norm(str(f.relative_to(root))) for k in ks) for ks in keys))
    if not hits:
        return ""
    import hashlib
    h = int(hashlib.md5(str(clip.get("id", 0)).encode()).hexdigest(), 16)
    return str(hits[h % len(hits)])


def groups(cfg):
    """Bin clips grouped by matchup, each with the capture that will be used (if any)."""
    speed = float(cfg.get("gameplay_speed", 2.0) or 2.0)
    out = {}
    for c in clips():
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
        longest = max(c["end"] - c["start"] for c in g["clips"])
        result.append({
            "matchup": g["matchup"], "names": g["names"], "file_name": file_name(g["matchup"]),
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
    parts = [p.strip() for p in re.split(r"\s+(?:vs\.?|v\.?|versus|and|&)\s+|,", text or "", flags=re.I) if p.strip()]
    if not parts:
        raise ValueError("Type the matchup, like “Hulk Hogan vs Jesse Ventura”.")
    for cid in clip_ids:
        db.update_clip(int(cid), gameplay_hint=", ".join(parts[:2]), gameplay="")
    return " vs ".join(parts[:2]) if len(parts) > 1 else f"{parts[0]} vs anyone"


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
                log(f"   copying {src.name} into your 2K folder as {dst.name}…")
            shutil.copy2(src, dst)
            use = dst
    for cid in clip_ids:
        db.update_clip(int(cid), gameplay=str(use), framing="split")
    return str(use)


def ready(cfg):
    """Bin clips whose capture now exists (attached, or saved in the 2K folder since)."""
    out = []
    for g in groups(cfg):
        if g["capture"]:
            out += [c["id"] for c in g["clips"]]
    return out
