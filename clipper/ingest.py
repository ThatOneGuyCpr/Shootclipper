"""Getting source media into the workspace: YouTube links or local files."""
import re
import time
from pathlib import Path

from . import applog, config, db, jobs, jsruntime, util, ytdlp


def make_workdir(workspace, iid, title):
    d = Path(workspace) / "interviews" / f"{iid:03d}_{util.slug(title, 40)}"
    d.mkdir(parents=True, exist_ok=True)
    return d


def add_local_file(cfg, path, preset):
    path = Path(path)
    title = path.stem
    try:
        info = util.probe(path)      # before anything is added, so a bad file leaves no trace
    except Exception:
        info = None
    if not info or info["duration"] <= 0:
        raise ValueError(f"“{path.name}” isn't a video or audio file that can be read.")
    iid = db.add_interview(title, source_path=str(path), preset=preset)
    wd = make_workdir(cfg["workspace"], iid, title)
    db.update_interview(iid, workdir=str(wd), duration=info["duration"], status="queued")
    return iid


def video_key(url):
    """The same key for every way of writing one YouTube link (youtu.be, shorts, &t=, ?si=)."""
    m = re.search(r"(?:youtu\.be/|youtube(?:-nocookie)?\.com/(?:watch\?(?:[^#]*&)?v=|shorts/|live/|embed/|v/))([\w-]{11})", url or "")
    return "yt:" + m.group(1) if m else (url or "").strip().split("#")[0].rstrip("/")


def already_added(url):
    """The interview this link is already in the list as, or None. Deleted ones don't count."""
    key = video_key(url)
    return next((i for i in db.list_interviews() if i.get("url") and i["status"] != "archived"
                 and video_key(i["url"]) == key), None)


def add_url(cfg, url, preset):
    iid = db.add_interview(url, url=url, preset=preset)
    wd = make_workdir(cfg["workspace"], iid, "download")
    db.update_interview(iid, workdir=str(wd), status="queued")
    return iid


# YouTube hands out video links through several of its own apps, and sometimes refuses the very
# link it just gave (HTTP 403). The other routes are worth trying before giving up: the Vision Pro
# app's links work at once, while the TV app's are held until the video's opening ad would have
# ended, so that one gets a longer wait. Named in yt-dlp's player_client terms.
VISION = {"extractor_args": {"youtube": {"player_client": ["visionos"]}}}
TV = {"extractor_args": {"youtube": {"player_client": ["tv_samsung"]}}}
AD_MARGIN, LONG_WAIT = 2, 30        # seconds past the time yt-dlp expects a link to open


def download(interview, log, cfg=None):
    """Download with yt-dlp into the interview's workdir. Returns (path, title).

    One plain try first. If YouTube refuses the link, try its other routes; if it asks for a
    sign-in check (or still refuses), use the sign-in from Settings. If all that fails, fetch a
    newer yt-dlp, first the latest release and then the nightly preview, and try again."""
    cfg = cfg or config.load()
    jsruntime.ensure(log)
    youtube = "youtu" in (interview.get("url") or "")
    cookies = ytdlp.cookie_opts(cfg)
    tried = []

    def attempt(note="", extra=None, wait=AD_MARGIN):
        """(result, None) or (None, error)."""
        if note:
            log(f"   {note}")
        try:
            return _download(interview, log, extra=extra, wait=wait, tried=tried), None
        except jobs.Cancelled:
            raise
        except Exception as e:
            return None, e

    def all_routes(note=""):
        done, err = attempt(note)
        first = err
        if err and youtube and ytdlp.refused(err):
            # Each route can fail in its own way (one may have no usable format), so a different
            # error from one doesn't rule out the next.
            for note, extra, wait in (
                    ("YouTube refused that link. Trying another way in…", VISION, AD_MARGIN),
                    (f"That didn't work either. Trying once more with a {LONG_WAIT}-second wait…", TV, LONG_WAIT)):
                done, err = attempt(note, extra, wait)
                if not err or ytdlp.asked_to_sign_in(err):
                    break
        if err and cookies and (ytdlp.asked_to_sign_in(err) or (youtube and ytdlp.refused(first))):
            why = "asked for a sign-in check" if ytdlp.asked_to_sign_in(err) else "is still refusing"
            done, err = attempt(f"YouTube {why}. Trying again with your YouTube sign-in…", cookies,
                                LONG_WAIT if ytdlp.refused(first) else AD_MARGIN)
        if err and ytdlp.refused(first) and not ytdlp.asked_to_sign_in(err):
            err = first                 # the refusal is the real story, not how the last route failed
        return done, err

    done, err = all_routes()
    if err and ytdlp.update(log):
        done, err = all_routes("trying the download again…")
    if err and youtube and ytdlp.maybe_outdated(err) and ytdlp.update(log, preview=True):
        done, err = all_routes("trying the download again…")
    if not err:
        return done
    text = _plain_error(err)
    if youtube and ytdlp.refused(err):
        text += f"\n{ytdlp.refused_hint(cfg)}\nLinks refused: {'; '.join(dict.fromkeys(tried)) or 'unknown'}"
    elif ytdlp.asked_to_sign_in(err) or "cookie" in str(err).lower():
        text += f"\n{ytdlp.signin_hint(cfg, err)}"
    raise RuntimeError(text) from err


def _plain_error(e):
    """yt-dlp's messages, minus the colour codes and its own 'ERROR:' prefix."""
    text = re.sub(r"\x1b\[[0-9;]*m", "", str(e)).strip()
    text = re.sub(r"^ERROR:\s*", "", text)
    return f"Download failed: {text[:300]}"


class _Notes:
    """Collects yt-dlp's warnings, which say why formats were skipped, for the log file."""
    def __init__(self):
        self.lines = []

    def debug(self, msg):
        pass

    info = error = debug

    def warning(self, msg):
        self.lines.append(str(msg)[:300])


def _before_download(yt_dlp, wait, tried):
    """Runs between getting the links and using them: note which app they came from, and wait
    out YouTube's ad hold here, where Stop still works."""
    class Hold(yt_dlp.postprocessor.PostProcessor):
        def run(self, info):
            formats = info.get("requested_formats") or [info]
            apps = {m.group(1) for f in formats if (m := re.search(r"[?&]c=(\w+)", f.get("url") or ""))}
            tried.append(f"{'/'.join(sorted(apps)) or info.get('extractor_key')} "
                         f"{'+'.join(str(f.get('format_id')) for f in formats)}")
            opens = max((f.get("available_at") or 0 for f in formats), default=0)
            if opens:
                # Never more than two minutes, whatever the ad claims.
                until = min(opens + wait, time.time() + 120)
                while time.time() < until:
                    jobs.check()
                    time.sleep(0.25)
            return [], info
    return Hold()


def _download(interview, log, extra=None, wait=0, tried=None):
    wd = Path(interview["workdir"])
    last = {"pct": -10}

    def hook(d):
        jobs.check()  # Stop pressed: abort the download (the partial file resumes next time)
        if d.get("status") == "downloading":
            total = d.get("total_bytes") or d.get("total_bytes_estimate") or 0
            if total:
                pct = int(d.get("downloaded_bytes", 0) * 100 / total)
                if pct >= last["pct"] + 10:
                    last["pct"] = pct
                    log(f"   downloading… {pct}%")

    notes = _Notes()
    opts = {
        # 1080p max is plenty for a 9:16 crop and keeps files manageable.
        "format": "bv*[height<=1080][ext=mp4]+ba[ext=m4a]/b[height<=1080][ext=mp4]/b[height<=1080]/b",
        "merge_output_format": "mp4",
        "outtmpl": str(wd / "source.%(ext)s"),
        "quiet": True,
        "no_warnings": True,
        "noplaylist": True,
        "progress_hooks": [hook],
        "logger": notes,
        **jsruntime.opts(),
        **(extra or {}),
    }
    with ytdlp.session() as yt_dlp, yt_dlp.YoutubeDL(opts) as ydl:
        ydl.add_post_processor(_before_download(yt_dlp, wait, tried if tried is not None else []), when="before_dl")
        try:
            info = ydl.extract_info(interview["url"], download=True)
        except Exception as e:
            jobs.check()
            applog.write(f"Download attempt failed ({(extra or {}).get('extractor_args') or 'usual way'}, "
                         f"yt-dlp {yt_dlp.version.__version__}): {e}\n" + "\n".join(notes.lines[:10]))
            raise
        title = info.get("title") or "interview"
    # An attempt that failed halfway can leave its picture-only half behind (source.f137.mp4).
    # Only plain "source" is the whole video.
    path = next((p for p in wd.glob("source.*") if p.stem == "source" and p.suffix.lower() in
                 (".mp4", ".mkv", ".webm", ".mov")), None)
    if not path:
        raise RuntimeError("Download finished but no video file was found.")
    for p in wd.glob("source.f*"):
        p.unlink(missing_ok=True)
    return path, title
