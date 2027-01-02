"""Match your own WWE 2K captures to a clip by wrestler name.

Works with either layout in the 2K folder:
  2K\\Ventura vs Hogan.mp4          (names in the filename)
  2K\\Jim Cornette\\vs HBK.mp4       (subfolder per wrestler)
Nicknames from names.txt count ("Shawn Michaels = HBK"), as do last names nobody else shares.
A capture is used only when it has everyone in the clip's matchup.
"""
import hashlib
import re
from pathlib import Path

from . import config

VIDEO_EXT = {".mp4", ".mov", ".mkv", ".webm", ".avi", ".m4v"}


def _norm(s):
    return " " + re.sub(r"[^a-z0-9]+", " ", s.lower()).strip() + " "


def library(folder):
    if not folder:
        return []
    root = Path(folder)
    if not root.exists():
        return []
    return [p for p in root.rglob("*") if p.suffix.lower() in VIDEO_EXT]


def keys_for(name, aliases, names=None):
    """Strings that identify this person in a filename. A last name on its own counts only when
    nobody else in names.txt shares it (Randy and Bob Orton, the Harts, the Rhodes family)."""
    keys = [name] + aliases.get(name, [])
    parts = name.split()
    last = parts[-1] if parts else ""
    if len(last) >= 5:
        others = names if names is not None else config.load_names()
        shared = any(o != name and o.split() and o.split()[-1].lower() == last.lower() for o in others)
        if not shared:
            keys.append(last)
    return [_norm(k) for k in keys if k]


def matchup_names(clip):
    """Who has to be in the capture: the two wrestlers Claude picked for this clip, or the
    speaker when it picked none. Names that only come up in the story don't count, or a
    Rowan story that mentions Orton would get Foley vs Orton."""
    out = [n.strip() for n in (clip.get("gameplay_hint") or "").split(",") if n.strip()]
    if not out and (clip.get("speaker") or "").strip():
        out = [clip["speaker"].strip()]
    return out[:2]


def _matches(folder, clip):
    files = library(folder)
    want = matchup_names(clip)
    if not files or not want:
        return []
    root = Path(folder)
    aliases = config.load_aliases()
    names = config.load_names()
    keys = [keys_for(n, aliases, names) for n in want]
    return sorted(f for f in files
                  if all(any(k in _norm(str(f.relative_to(root))) for k in ks) for ks in keys))


def fits(folder, clip, path):
    """Whether this capture's name has everyone in the clip's matchup."""
    want = matchup_names(clip)
    if not path or not want:
        return True
    try:
        hay = _norm(str(Path(path).relative_to(Path(folder))))
    except ValueError:
        hay = _norm(Path(path).name)
    aliases, names = config.load_aliases(), config.load_names()
    return all(any(k in hay for k in keys_for(n, aliases, names)) for n in want)


def same_file(a, b):
    return bool(a and b) and Path(a).resolve() == Path(b).resolve()


def _among(f, others):
    """Is this file one of the others (a path, or a list of them)?"""
    return any(same_file(f, o) for o in ([others] if isinstance(others, (str, Path)) else others or []))


def pick(folder, clip, avoid=""):
    """The capture to use, or '' if none (other than `avoid`) has everyone in the clip's matchup."""
    hits = [f for f in _matches(folder, clip) if not _among(f, avoid)]
    if not hits:
        return ""
    # Rotate between captures of the same matchup so a repeat doesn't reuse one file.
    h = int(hashlib.md5(str(clip.get("id", 0)).encode()).hexdigest(), 16)
    return str(hits[h % len(hits)])


def siblings(folder, primary, clip, avoid=""):
    """Other captures of the same matchup as `primary`. Used to fill time before the finish
    when one capture is too short at the chosen speed."""
    if not primary:
        return []
    return [str(f) for f in _matches(folder, clip) if not same_file(f, primary) and not _among(f, avoid)]
