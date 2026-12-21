"""Deno, the JavaScript runtime yt-dlp needs to solve YouTube's player challenges.

Without one, YouTube often answers with "Sign in to confirm you're not a bot", missing formats
or 403s. Deno on PATH is used if it's there; otherwise the app keeps its own copy in
%APPDATA%\\ShootClipper\\deno, fetched from Deno's GitHub releases and checked against the
published SHA-256 before use. It's refreshed about once a month.
"""
import hashlib
import io
import re
import shutil
import subprocess
import threading
import time
import urllib.request
import zipfile

from . import applog, config, util

BASE = "https://github.com/denoland/deno/releases/latest/download/"
ASSET = "deno-x86_64-pc-windows-msvc.zip" if util.IS_WINDOWS else "deno-x86_64-unknown-linux-gnu.zip"
EXE = "deno.exe" if util.IS_WINDOWS else "deno"
REFRESH = 30 * 86400

_lock = threading.Lock()


def _dir():
    return config.APP_DIR / "deno"


def path():
    """Deno to use, or "" if there isn't one yet."""
    own = _dir() / EXE
    if own.exists():
        return str(own)
    return shutil.which("deno") or ""


def opts():
    """yt-dlp options that point it at Deno (empty when there's none, so yt-dlp warns itself)."""
    p = path()
    return {"js_runtimes": {"deno": {"path": p}}} if p else {}


def _get(url, timeout):
    req = urllib.request.Request(url, headers={"User-Agent": "ShootClipper"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def _version(exe):
    """Run `deno --version` to prove the download works on this PC."""
    check = subprocess.run([str(exe), "--version"], capture_output=True, text=True, timeout=60,
                           creationflags=util.NO_WINDOW)
    if check.returncode != 0:
        raise RuntimeError(f"deno --version failed: {check.stderr.strip()[:200]}")
    return check.stdout.splitlines()[0] if check.stdout else "deno"


def fetch(log=None):
    """Download Deno into the app folder. Returns the path, or "" if it couldn't."""
    with _lock:
        try:
            if log:
                log("   getting Deno, which YouTube downloads need (one time, about 45 MB)…")
            blob = _get(BASE + ASSET, 300)
            listed = _get(BASE + ASSET + ".sha256sum", 30).decode("utf-8", "replace")
            want = re.search(r"\b[0-9a-fA-F]{64}\b", listed)
            if not want or hashlib.sha256(blob).hexdigest().lower() != want.group(0).lower():
                raise RuntimeError("the download didn't match Deno's published checksum")
            d = _dir()
            tmp = d.with_name("deno.tmp")
            shutil.rmtree(tmp, ignore_errors=True)
            tmp.mkdir(parents=True)
            with zipfile.ZipFile(io.BytesIO(blob)) as z:
                z.extract(EXE, tmp)                      # just the one file, by name
            exe = tmp / EXE
            exe.chmod(0o755)
            ver = _version(exe)
            old = d.with_name("deno.old")
            shutil.rmtree(old, ignore_errors=True)
            if d.exists():
                d.replace(old)                           # works even while the old exe is running
            tmp.replace(d)
            shutil.rmtree(old, ignore_errors=True)
            applog.write(f"Deno ready: {ver}")
            return str(d / EXE)
        except Exception as e:
            applog.write(f"Deno download failed: {e}")
            if log:
                log(f"   couldn't get Deno ({str(e)[:120]}). YouTube downloads may hit bot checks.")
            return ""


def ensure(log=None):
    """Deno's path, fetching it first if there's none."""
    return path() or fetch(log)


def refresh_if_due(log=None):
    """Run in the background when the app opens: get Deno if missing, and a newer one monthly."""
    own = _dir() / EXE
    if shutil.which("deno") and not own.exists():
        return
    if own.exists() and time.time() - own.stat().st_mtime < REFRESH:
        return
    fetch(log if not own.exists() else None)
