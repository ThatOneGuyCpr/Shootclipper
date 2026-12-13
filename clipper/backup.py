"""Back up and restore settings, lists and the clip library (videos aren't included).

A backup is a zip with a manifest, the settings and list files, and a consistent copy of the
database. Restoring saves a safety backup of the current state first, so it can be undone.
A copy is also made automatically about once a week in the data folder's backups folder.
"""
import datetime as dt
import json
import sqlite3
import tempfile
import time
import zipfile
from pathlib import Path

from . import config, db

FILES = ["config.json", "names.txt", "fixes.txt", "sources.json", "channels.txt",
         "blocked_channels.txt", "old_school.txt", "captures.json", "dismissed.json", ".lists_version"]
DB_NAME = "library.db"
KEEP_AUTO = 4
WEEK = 7 * 86400


def _version():
    try:
        from . import updater
        return updater.version() or ""
    except Exception:
        return ""


def folder():
    d = config.APP_DIR / "backups"
    d.mkdir(parents=True, exist_ok=True)
    return d


def default_name(prefix="ShootClipper backup"):
    return f"{prefix} {dt.datetime.now():%Y-%m-%d %H%M}.zip"


def make(dest):
    """Write a backup zip to dest and return its path."""
    dest = Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        snap = Path(tmp) / DB_NAME
        with db._lock:
            src = sqlite3.connect(config.DB_PATH)
            out = sqlite3.connect(snap)
            try:
                src.backup(out)
            finally:
                out.close()
                src.close()
        part = dest.with_suffix(".zip.part")
        with zipfile.ZipFile(part, "w", zipfile.ZIP_DEFLATED) as z:
            z.writestr("manifest.json", json.dumps({
                "app": "ShootClipper", "version": _version(),
                "created": time.time(), "clips": len(db.list_clips())}, indent=1))
            for name in FILES:
                p = config.APP_DIR / name
                if p.exists():
                    z.write(p, name)
            z.write(snap, DB_NAME)
        part.replace(dest)
    return dest


def auto(log=None):
    """A weekly safety copy in the data folder, keeping the last few."""
    try:
        d = folder()
        autos = sorted(d.glob("Weekly *.zip"), key=lambda p: p.stat().st_mtime)
        if autos and time.time() - autos[-1].stat().st_mtime < WEEK:
            return None
        if not config.DB_PATH.exists():
            return None
        made = make(d / default_name("Weekly"))
        for old in autos[:max(0, len(autos) + 1 - KEEP_AUTO)]:
            old.unlink(missing_ok=True)
        return made
    except Exception as e:
        if log:
            log(f"   weekly backup skipped: {e}")
        return None


def read(path):
    """Check a backup and return (manifest, names inside). Raises ValueError if it isn't one."""
    try:
        with zipfile.ZipFile(path) as z:
            names = set(z.namelist())
            if "manifest.json" not in names or DB_NAME not in names:
                raise ValueError
            man = json.loads(z.read("manifest.json"))
    except (zipfile.BadZipFile, ValueError, KeyError, json.JSONDecodeError, OSError):
        raise ValueError("That file isn't a Shoot Clipper backup.")
    if man.get("app") != "ShootClipper":
        raise ValueError("That file isn't a Shoot Clipper backup.")
    return man, names


def restore(path):
    """Replace settings, lists and the library with the backup's. Returns a summary dict.
    Paths in the backup's settings that don't exist on this PC (another computer's folders)
    keep this PC's values."""
    man, names = read(path)
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        with zipfile.ZipFile(path) as z:
            z.extract(DB_NAME, tmp)               # fixed names only: nothing can land elsewhere
            extracted = {n: z.read(n) for n in FILES if n in names}
        incoming = sqlite3.connect(tmp / DB_NAME)
        try:
            ok = incoming.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
            tables = {r[0] for r in incoming.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        except sqlite3.DatabaseError:
            ok, tables = False, set()
        if not ok or not {"clips", "interviews"} <= tables:
            incoming.close()
            raise ValueError("The library inside that backup is damaged, so nothing was changed.")

        safety = make(folder() / default_name("Before restore"))

        current = config.load()
        for name, data in extracted.items():
            if name == "config.json":
                try:
                    cfg = json.loads(data)
                except json.JSONDecodeError:
                    continue
                for key in ("workspace", "gameplay_dir"):
                    if cfg.get(key) and not Path(cfg[key]).exists():
                        cfg[key] = current.get(key, "")
                config.save(dict(current, **cfg))
            else:
                (config.APP_DIR / name).write_bytes(data)
        with db._lock:
            live = sqlite3.connect(config.DB_PATH)
            try:
                incoming.backup(live)
            finally:
                live.close()
                incoming.close()
    db.init()                                      # bring an older backup's tables up to date
    return {"clips": len(db.list_clips()), "interviews": len(db.list_interviews()),
            "created": man.get("created"), "safety": str(safety)}
