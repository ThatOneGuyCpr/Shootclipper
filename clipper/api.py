"""Everything the interface can ask for. The web UI calls these through pywebview's
js_api (window.pywebview.api.<name>) and gets back {"data": ...} or {"error": "..."}.

Only names without a leading underscore are exposed to JavaScript.
"""
import datetime as dt
import functools
import hashlib
import json
import re
import subprocess
import sys
import threading
import time
import traceback
from pathlib import Path
from urllib.parse import quote

from . import (analyze, applog, backup, cleanup, config, db, encoder, finalcheck, gameplay, ingest, jobs, jsruntime, models, news,
               obs, parts, pipeline, planner, posting, remind, render, screen, search, signals, tiktokstats, transcribe, twokbin, updater, util, ytdlp, winframe)

ROOT = Path(__file__).resolve().parent.parent

STATUS_LABEL = {
    "queued": "Queued", "downloaded": "Downloaded", "transcribed": "Transcribed",
    "prepped": "Ready to analyze", "needs_paste": "Waiting for paste",
    "analyzed": "Clips suggested", "done": "Done", "error": "Error",
}
STEP_LABELS = {"news": "News", "screen": "Find stories", "download": "Download", "transcribe": "Transcribe",
               "analyze": "Analyze", "render": "Render", "preview": "Preview file"}
CLIP_FIELDS = {"start", "end", "hook", "context_card", "caption", "hashtags", "framing",
               "gameplay", "speaker", "notes", "show_hook"}
VIDEO_TYPES = ("Video files (*.mp4;*.mov;*.mkv;*.avi;*.webm;*.m4v)", "All files (*.*)")


def _source_deleted(iv):
    """True when the interview had a video file and it's gone (cleaned up or deleted by hand).
    Queued links that haven't downloaded yet have no file, so they stay."""
    src = iv.get("source_path") or ""
    return bool(src) and not Path(src).exists()


def _yt_thumb(url):
    key = ingest.video_key(url)
    return f"https://i.ytimg.com/vi/{key[3:]}/mqdefault.jpg" if key.startswith("yt:") else ""


def exposed(fn):
    @functools.wraps(fn)
    def wrap(self, *args):
        try:
            return {"data": fn(self, *args)}
        except Exception as e:
            applog.write(f"UI call {fn.__name__} failed: {e}\n{traceback.format_exc(limit=4)}")
            return {"error": str(e) or e.__class__.__name__}
    return wrap


class Api:
    def __init__(self):
        self._cfg = config.load()
        db.init()
        self._window = None
        self._hwnd, self._frame = 0, ""       # set by winframe when the page draws the title bar
        self._token = ""
        self._lock = threading.RLock()
        self._busy = False
        self._label = ""
        self._steps = []
        self._progress = 0.0
        self._job_error = ""
        self._log_lines = []
        self._rev = 1
        self._last_poll = dt.datetime.now()
        self._recorder = obs.Recorder()
        self._session = obs.Session()
        self._badges = None
        self._log("Shoot Clipper started")
        if not self._cfg.get("recordings_trusted"):
            twokbin.trust_recordings(self._cfg)
            self._cfg["recordings_trusted"] = True
            config.save(self._cfg)
        if not util.have("ffmpeg") or not util.have("ffprobe"):
            self._log("⚠ ffmpeg wasn't found. Install it (winget install Gyan.FFmpeg) and restart.")
        if self._cfg.get("analysis_mode") == "api" and not config.get_api_key():
            self._log("⚠ No API key yet. Add one in Settings, or switch Analysis to Paste.")
        self._update = None
        if updater.FROZEN:
            threading.Thread(target=self._check_update_bg, daemon=True).start()
        threading.Thread(target=self._cleanup_bg, daemon=True).start()
        threading.Thread(target=lambda: backup.auto(self._log), daemon=True).start()
        threading.Thread(target=lambda: ytdlp.update_if_due(self._log), daemon=True).start()
        threading.Thread(target=lambda: jsruntime.refresh_if_due(self._log), daemon=True).start()
        threading.Thread(target=lambda: models.refresh(self._cfg, self._log), daemon=True).start()

    # ── internals ───────────────────────────────────────────────────────────

    def _log(self, msg):
        msg = str(msg)
        applog.write(msg)
        with self._lock:
            self._log_lines.append(msg)

    def _bump(self):
        with self._lock:
            self._rev += 1

    def _step(self, key, state):
        with self._lock:
            for s in self._steps:
                if s["key"] == key:
                    s["state"] = state

    def _set_progress(self, p):
        self._progress = float(p)

    def _start(self, label, steps, fn):
        with self._lock:
            if self._busy:
                raise RuntimeError(f"{self._label} is still running. Press Stop first, or wait for it.")
            self._busy, self._label, self._job_error, self._progress = True, label, "", 0.0
            self._steps = [{"key": k, "label": STEP_LABELS[k], "state": "pending"} for k in steps]
            jobs.reset()

        def work():
            try:
                fn()
            except jobs.Cancelled:
                self._log("■ Stopped. Anything that finished is kept; Make clips picks up from here.")
                with self._lock:
                    for s in self._steps:
                        if s["state"] == "active":
                            s["state"] = "stopped"
            except Exception as e:
                self._job_error = str(e)
                self._log(f"✗ {e}")
                applog.write(traceback.format_exc(limit=6))
                with self._lock:
                    for s in self._steps:
                        if s["state"] == "active":
                            s["state"] = "error"
            finally:
                # Clear a pressed Stop, or it would kill the next ffmpeg call the interface
                # makes on its own (thumbnails, previews).
                jobs.reset()
                with self._lock:
                    for s in self._steps:
                        if s["state"] == "active":
                            s["state"] = "done"
                    self._busy = False
                    self._rev += 1

        threading.Thread(target=work, daemon=True).start()
        return True

    def _media(self, path):
        if not path:
            return ""
        p = Path(path)
        if not p.exists():
            return ""
        return f"/media?p={quote(str(p))}&k={self._token}&v={int(p.stat().st_mtime)}"

    def _media_allowed(self, path):
        try:
            p = Path(path).resolve()
        except Exception:
            return False
        roots = [self._cfg.get("workspace"), self._cfg.get("gameplay_dir")]
        for r in roots:
            if r:
                try:
                    p.relative_to(Path(r).resolve())
                    return True
                except ValueError:
                    pass
        known = {i["source_path"] for i in db.list_interviews() if i.get("source_path")}
        known |= {c["output_path"] for c in db.list_clips() if c.get("output_path")}
        known |= {c["gameplay"] for c in db.list_clips() if c.get("gameplay")}
        return any(k and Path(k).resolve() == p for k in known)

    def _dialog(self, kind, **kw):
        if not self._window:
            raise RuntimeError("File pickers need the desktop window.")
        import webview
        if hasattr(webview, "FileDialog"):
            t = {"open": webview.FileDialog.OPEN, "folder": webview.FileDialog.FOLDER,
                 "save": webview.FileDialog.SAVE}[kind]
        else:
            t = {"open": webview.OPEN_DIALOG, "folder": webview.FOLDER_DIALOG, "save": webview.SAVE_DIALOG}[kind]
        res = self._window.create_file_dialog(t, **kw)
        if isinstance(res, str):
            return [res]
        return list(res) if res else []

    def _thumb(self, clip):
        out = clip.get("output_path") or ""
        if not out or not Path(out).exists():
            return ""
        d = Path(self._cfg["workspace"]) / ".thumbs"
        d.mkdir(parents=True, exist_ok=True)
        key = hashlib.md5(f"{out}{Path(out).stat().st_mtime}".encode()).hexdigest()[:16]
        t = d / f"{key}.jpg"
        if not t.exists():
            try:
                dur = util.probe(out)["duration"]
                util.run(["ffmpeg", "-y", "-v", "error", "-ss", f"{dur * 0.35:.2f}", "-i", out,
                          "-frames:v", "1", "-vf", "scale=360:640", "-q:v", "4", str(t)])
            except Exception:
                return ""
        return self._media(t)

    # ── status ──────────────────────────────────────────────────────────────

    @exposed
    def poll(self, since=0):
        self._last_poll = dt.datetime.now()
        session = self._session.status()            # outside our lock: the session logs through it
        recording = self._recorder.status() or self._session_recording(session)
        with self._lock:
            lines = self._log_lines[int(since):]
            return {"busy": self._busy, "label": self._label, "steps": list(self._steps),
                    "progress": self._progress, "error": self._job_error, "rev": self._rev,
                    "log": lines, "next": int(since) + len(lines),
                    "update": self._update["latest"] if self._update else "",
                    "bin": self._bin_count(), **self._waiting(), "recording": recording, "session": session}

    @exposed
    def window_action(self, what):
        """The page's own title bar: minimize, maximize, close, or grab the bar or top edge."""
        if self._hwnd:
            winframe.action(self._hwnd, what)

    @exposed
    def window_state(self):
        return {"maximized": bool(self._hwnd) and winframe.maximized(self._hwnd)}

    def _waiting(self):
        """Numbers for the Review and Library badges: only clips you'd see on those screens."""
        now = time.time()
        if self._badges and self._badges[0] == self._rev and now - self._badges[1] < 10:
            return self._badges[2]
        shown = {i["id"] for i in db.list_interviews() if i["status"] in ("analyzed", "done")
                 and not i.get("review_hidden") and i["source_path"] and Path(i["source_path"]).exists()}
        clips = db.list_clips(statuses=["suggested", "rendered"])
        counts = {"to_review": sum(c["status"] == "suggested" and c["interview_id"] in shown for c in clips),
                  "to_post": sum(c["status"] == "rendered" for c in clips)}
        self._badges = (self._rev, now, counts)
        return counts

    def _bin_count(self):
        try:
            return len(twokbin.clips())
        except Exception:
            return 0

    @exposed
    def get_state(self):
        cfg = self._cfg
        posting.settle()
        rows = db.list_interviews()
        clips = db.list_clips()
        by_iv = {}
        for c in clips:
            by_iv[c["interview_id"]] = by_iv.get(c["interview_id"], 0) + 1
        interviews = [{
            "id": i["id"], "title": i["title"], "status": i["status"],
            "status_label": STATUS_LABEL.get(i["status"], i["status"]),
            "clips": by_iv.get(i["id"], 0), "duration": i.get("duration") or 0,
            "topic": i.get("topic") or "", "error": i.get("error") or "", "url": i.get("url") or "",
        } for i in rows if i["status"] != "archived" and not _source_deleted(i)][:60]
        return {
            "cfg": cfg, "has_key": bool(config.get_api_key()),
            "ffmpeg": util.have("ffmpeg") and util.have("ffprobe"),
            "presets": list(config.load_sources().keys()),
            "models": models.options(),
            "counts": {s: sum(1 for c in clips if c["status"] == s)
                       for s in ("suggested", "approved", "rendered", "scheduled", "posted")},
            "interviews": interviews,
            "news": news.load_news(cfg),
            "picks": [dict(p, thumb=_yt_thumb(p["url"])) for p in pipeline.fresh_picks(cfg)][:8],
            "log_path": str(applog.path()),
            "version": updater.version(), "installed": updater.FROZEN,
            "data_dir": str(config.APP_DIR),
        }

    # ── home ────────────────────────────────────────────────────────────────

    def _go(self, label, iid=None, ask=False):
        def job():
            lock = util.RunLock(config.APP_DIR / "run.lock")
            if not lock.acquire():
                raise RuntimeError("The daily run is making clips right now. Try again when it finishes.")
            try:
                outs = pipeline.go(self._cfg, self._log, self._set_progress, self._step, iid=iid, ask=ask)
            finally:
                lock.release()
            if outs and self._cfg.get("open_folder_when_done"):
                try:
                    util.open_path(pipeline.ready_dir(self._cfg))
                except Exception:
                    pass
        return self._start(label, ["screen", "download", "transcribe", "analyze", "render"], job)

    @exposed
    def make_clips(self):
        return self._go("Making clips", ask=self._cfg.get("pick_mode", "ask") == "ask")

    @exposed
    def make_interview(self, iid):
        """Make clips from one interview on Home (also how a failed one is retried)."""
        iid = int(iid)
        iv = db.get_interview(iid)
        if not iv:
            raise ValueError("That interview is no longer in the list.")
        if iv["status"] == "error":
            db.update_interview(iid, status="queued" if not iv["source_path"] else "downloaded",
                                error="", attempts=0)
        return self._go("Making clips", iid=iid)

    @exposed
    def make_from_pick(self, url):
        with self._lock:
            if self._busy:
                raise RuntimeError("Something is already running. Stop it first, or queue this one.")
        iid = pipeline.queue_pick(self._cfg, url)
        self._bump()
        return self._go("Making clips", iid=iid)

    # ── search ──────────────────────────────────────────────────────────────

    @exposed
    def search_library(self, term):
        """Your clips, and moments in your interviews, that feature the term."""
        found = search.library(self._cfg, term)
        clips = [{**{k: r["clip"][k] for k in ("id", "title", "rating", "status", "start", "end", "scheduled_for", "views")},
                  "part": r["clip"].get("part") or 0, "speaker": r["clip"].get("speaker") or "",
                  "interview": r["clip"]["interview_title"], "said": r["said"], "by": r["by"], "about": r["about"],
                  "match": r["match"], "thumb": self._thumb(r["clip"])} for r in found["clips"]]
        ivs = [{"id": r["interview"]["id"], "title": r["interview"]["title"], "mentions": r["mentions"],
                "spots": len(r["moments"]), "moments": r["moments"][:3],
                "transcribed": r["interview"]["status"] in ("transcribed", "prepped", "needs_paste", "analyzed", "done")}
               for r in found["interviews"]]
        return {"term": found["term"], "clips": clips, "interviews": ivs}

    @exposed
    def search_youtube(self, term):
        return [dict(c, thumb=f"https://i.ytimg.com/vi/{screen.video_id(c['url'])}/mqdefault.jpg")
                for c in search.youtube(self._cfg, term)]

    @exposed
    def search_mentions(self, url, term):
        return search.mentions(url, term, self._cfg)

    @exposed
    def search_make(self, url, title, term, duration=0, now=True):
        """Make clips about the term from a YouTube result, or queue it for later."""
        with self._lock:
            if now and self._busy:
                raise RuntimeError("Something is already running. Stop it first, or queue this one.")
        iid = search.add(self._cfg, url, title, term, duration)
        self._log(f"Queued {title} for clips about {term}")
        self._bump()
        return self._go("Making clips", iid=iid) if now else True

    @exposed
    def clips_about(self, iid, term):
        """Have Claude look through an interview you already have for clips about the term."""
        if self._cfg.get("analysis_mode") != "api":
            raise RuntimeError("Finding clips this way needs API mode. Switch Analysis to API in Settings.")
        term = search.Term(term)
        if not term:
            raise ValueError("Type a name or a word to search for.")
        return self._start(f"Finding clips about {term.text}", ["analyze"],
                           lambda: pipeline.clips_about(self._cfg, int(iid), term.text, self._log, self._step))

    @exposed
    def dismiss_pick(self, url):
        news.dismiss(url)
        self._bump()
        return True

    @exposed
    def stop(self):
        with self._lock:
            if not self._busy:
                return False
        jobs.request()
        self._log("Stopping…")
        return True

    @exposed
    def run_interview(self, iid):
        return self._start("Processing interview", ["screen", "download", "transcribe", "analyze"],
                           lambda: pipeline.process_interview(self._cfg, int(iid), self._log,
                                                              self._set_progress, self._step))

    @exposed
    def add_url(self, url, preset):
        url = (url or "").strip()
        if not url.lower().startswith("http"):
            raise ValueError("Paste a full link, starting with https://")
        have = ingest.already_added(url)
        if have:
            raise ValueError(f"That video is already in Your interviews: “{have['title']}”. Delete it there first to start over.")
        iid = ingest.add_url(self._cfg, url, preset or "None / unknown")
        self._log(f"Queued {url}")
        self._bump()
        return iid

    @exposed
    def add_files(self, preset):
        files = self._dialog("open", allow_multiple=True, file_types=VIDEO_TYPES)
        for f in files:
            ingest.add_local_file(self._cfg, f, preset or "None / unknown")
            self._log(f"Queued {Path(f).name}")
        self._bump()
        return len(files)

    @exposed
    def queue_pick(self, url):
        iid = pipeline.queue_pick(self._cfg, url)
        self._log(f"Queued {db.get_interview(iid)['title']}")
        self._bump()
        return iid

    @exposed
    def remove_interview(self, iid):
        """Delete an interview: its row, suggestions and folder. Finished clips in Ready to post stay."""
        iid = int(iid)
        iv = db.get_interview(iid)
        if not iv:
            return 0
        with self._lock:
            if self._busy and self._label.startswith("Making"):
                raise RuntimeError("Stop the current job before deleting an interview.")
        freed = cleanup.delete_interview_files(self._cfg, iv)
        finished = [c for c in db.list_clips(iid) if c["status"] in ("rendered", "scheduled", "posted")]
        if finished:
            # Keep finished clips (and their stats): hide the interview instead of deleting it.
            for c in db.list_clips(iid):
                if c not in finished:
                    db.delete_clip(c["id"])
            db.update_interview(iid, status="archived", source_path="")
        else:
            db.delete_interview(iid)
        self._log(f"Deleted “{iv['title']}”" + (f", freed {freed / 1e9:.1f} GB" if freed > 5e7 else ""))
        self._bump()
        return freed

    @exposed
    def storage(self):
        return cleanup.usage(self._cfg)

    @exposed
    def cleanup_now(self):
        def job():
            n, freed = cleanup.run(self._cfg, self._log)
            if not n:
                self._log("Nothing old enough to clean up with the current settings.")
        return self._start("Cleaning up", [], job)

    def _cleanup_bg(self):
        try:
            cleanup.run(self._cfg, self._log)
        except Exception as e:
            applog.write(f"Startup cleanup failed: {e}")

    @exposed
    def open_url(self, url):
        import webbrowser
        if not str(url).startswith("https://"):
            raise ValueError("Not a web link.")
        webbrowser.open(url)
        return True

    @exposed
    def scout_news(self):
        if self._cfg.get("analysis_mode") == "paste":
            raise RuntimeError("News search needs API mode. In Paste mode, use Settings > Copy news request.")

        def job():
            self._step("news", "active")
            news.scout(self._cfg, self._log)
        return self._start("Checking wrestling news", ["news"], job)

    @exposed
    def discover(self):
        if self._cfg.get("analysis_mode") == "paste":
            raise RuntimeError("Finding interviews needs API mode. Switch Analysis to API in Settings.")

        def job():
            self._step("news", "active")
            if not news.news_is_fresh(self._cfg):
                news.scout(self._cfg, self._log)
            found = pipeline.find_candidates(self._cfg, self._log, more=True)
            self._log(f"☞ {len(found)} interviews to choose from under Found interviews.")
        return self._start("Finding interviews", ["news"], job)

    @exposed
    def packet(self, iid):
        text, sheet = pipeline.packet_for(self._cfg, int(iid))
        return {"text": text, "sheet": str(sheet) if sheet.exists() else ""}

    @exposed
    def paste_reply(self, iid, text):
        n = pipeline.accept_pasted(self._cfg, int(iid), text)
        self._log(f"✓ {n} clip ideas loaded")
        self._bump()
        return n

    @exposed
    def news_packet(self):
        return news.scout_packet()

    @exposed
    def paste_news(self, text):
        news.save_pasted_topics(self._cfg, text)
        self._bump()
        return True

    # ── review ──────────────────────────────────────────────────────────────

    @exposed
    def review_list(self, open_iv=None, open_clip=None):
        """Interviews and their clips. Opening an interview from Home, or one of its clips from
        another screen, brings it back if it was cleared from the list."""
        if open_clip and not open_iv:
            open_iv = (db.get_clip(int(open_clip)) or {}).get("interview_id")
        if open_iv:
            db.update_interview(int(open_iv), review_hidden=0)
        out = []
        for i in db.list_interviews():
            if i.get("review_hidden"):
                continue
            if i["status"] not in ("analyzed", "done"):
                continue
            if not (i["source_path"] and Path(i["source_path"]).exists()):
                continue    # the video was deleted: its clips can't be previewed or re-cut
            clips = [{
                "id": c["id"], "title": c["title"], "rating": c["rating"], "status": c["status"],
                "part": c.get("part") or 0,
                "start": c["start"], "end": c["end"], "framing": c["framing"],
                "timely": c["why"].startswith("[Timely"),
                # Only worth flagging while the clip can still be changed.
                "short": c["status"] in ("suggested", "approved", "needs_2k") and render.too_short(self._cfg, c),
                "repeat": c["status"] in ("suggested", "approved", "needs_2k") and bool(c.get("repeat_of")),
            } for c in db.list_clips(i["id"])]
            out.append({"id": i["id"], "title": i["title"], "summary": i.get("summary") or "",
                        "speakers": i.get("speakers") or "", "clips": clips})
        return out

    @exposed
    def clip_detail(self, cid):
        c = db.get_clip(int(cid))
        if not c:
            raise ValueError("That clip no longer exists.")
        iv = db.get_interview(c["interview_id"])
        wd = Path(iv["workdir"])
        data = transcribe.load(wd) or {"segments": [], "duration": iv.get("duration") or 0}
        total = data.get("duration") or iv.get("duration") or c["end"]
        length = c["end"] - c["start"]
        pad = min(90.0, max(20.0, 0.6 * length))
        w0, w1 = max(0.0, c["start"] - pad), min(total, c["end"] + pad)
        words = [w for w in transcribe.all_words(data) if w["e"] >= w0 and w["s"] <= w1]
        peaks, rate = [], signals.PEAK_RATE
        try:
            pk = signals.load_peaks(iv["source_path"], wd)
            rate = pk["rate"]
            peaks = pk["peaks"][int(w0 * rate):int(w1 * rate) + 1]
        except Exception:
            pass
        proxy = wd / "preview_proxy.mp4"
        flags = []
        try:
            flags = json.loads(c["flags"] or "[]")
        except Exception:
            pass
        return {
            "clip": c, "flags": flags,
            "interview": {"id": iv["id"], "title": iv["title"], "duration": total,
                          "preset": iv.get("source_preset") or "",
                          "source_label": iv.get("source_label") or ""},
            "source_url": self._media(proxy) if proxy.exists() else self._media(iv["source_path"]),
            "is_proxy": proxy.exists(),
            "output_url": self._media(c.get("output_path")),
            "gameplay_name": Path(c["gameplay"]).name if c.get("gameplay") else "",
            "window": [w0, w1], "words": words, "peaks": peaks, "peak_rate": rate,
            "gaps": transcribe.missing(data, w0, w1) if data.get("partial") else [],
            "speed": self._cfg.get("gameplay_speed", 2.0),
            # Seconds the context card and cold open add, so Review can show the finished length.
            "extra": round(render.final_length(self._cfg, c) - (c["end"] - c["start"]), 2),
            "minute_rule": bool(self._cfg.get("minute_rule", True)),
            "repeat": self._repeat_of(c),
            "hook_shown": render.shows_hook(self._cfg, c),
            "part": c.get("part") or 0, "partner": (parts.partner(c) or {}).get("id"),
            "own_match": bool(c.get("own_match")), "matchup": twokbin.matchup(c),
            # With a match each, the capture this part would get by itself, if there is one.
            "own_next": Path(parts.pick(self._cfg, c)).name if c.get("own_match") else "",
            "preview_url": self._preview(c),
            "game_off": self._game_off(c),
        }

    def _preview(self, c):
        """The quick preview, while it's newer than the finished video."""
        p, out = pipeline.preview_path(self._cfg, c["id"]), Path(c.get("output_path") or "")
        if not p.exists() or (c.get("output_path") and out.exists() and out.stat().st_mtime > p.stat().st_mtime):
            return ""
        return self._media(p)

    def _game_off(self, c):
        """The matchup a finished clip's 2K should have shown, when its capture doesn't have it
        (renders from before matching got strict). Captures you picked yourself are left alone."""
        if c.get("framing") != "split" or not c.get("gameplay") or c.get("gameplay_pinned"):
            return ""
        if gameplay.fits(self._cfg.get("gameplay_dir", ""), c, c["gameplay"]):
            return ""
        return twokbin.matchup(c)

    def _repeat_of(self, c):
        o = db.get_clip(int(c.get("repeat_of") or 0)) if c.get("repeat_of") else None
        if not o:
            return None
        iv = db.get_interview(o["interview_id"]) or {}
        return {"title": o["title"], "status": o["status"], "interview": iv.get("title", ""),
                "interview_id": o["interview_id"]}

    @exposed
    def extend_transcript(self, cid):
        """Transcribe a minute either side of a clip, for interviews where only the story
        sections were transcribed and you want to move a clip's edges past them."""
        c = db.get_clip(int(cid))
        iv = db.get_interview(c["interview_id"])

        def job():
            self._step("transcribe", "active")
            src = pipeline.ensure_source(iv, self._log)
            data = transcribe.load(src["workdir"])
            transcribe.cover(src["source_path"], src["title"], src["workdir"], self._cfg, data,
                             max(0.0, c["start"] - 60), c["end"] + 60, self._log, margin=0)
        return self._start("Transcribing more", ["transcribe"], job)

    @exposed
    def update_clip(self, cid, fields):
        clean = {k: v for k, v in (fields or {}).items() if k in CLIP_FIELDS}
        for k in ("start", "end"):
            if k in clean:
                clean[k] = round(float(clean[k]), 2)
        if "start" in clean and "end" in clean and clean["end"] - clean["start"] < 1:
            raise ValueError("A clip needs to be at least a second long.")
        db.update_clip(int(cid), **clean)
        if {"caption", "hashtags"} & set(clean):     # keep the .txt beside the video in step
            c = db.get_clip(int(cid))
            if c.get("output_path") and Path(c["output_path"]).exists():
                Path(c["output_path"]).with_suffix(".txt").write_text(render.post_text(c), encoding="utf-8")
        return True

    @exposed
    def clear_review(self, iid):
        """Take an interview out of Review: its unfinished clips are rejected (leaving the 2K bin
        too). Finished, scheduled and posted clips stay in Library. Returns how many were removed."""
        iv = db.get_interview(int(iid))
        gone = [c for c in db.list_clips(int(iid)) if c["status"] in ("suggested", "approved", twokbin.STATUS)]
        for c in gone:
            db.update_clip(c["id"], status="rejected")
        db.update_interview(int(iid), review_hidden=1, status="done")
        self._log(f"Removed “{iv['title']}” from Review ({len(gone)} clip{'' if len(gone) == 1 else 's'})")
        self._bump()
        return len(gone)

    @exposed
    def set_clip_status(self, cid, status):
        if status not in ("suggested", "approved", "rejected"):
            raise ValueError("Unknown status")
        db.update_clip(int(cid), status=status)
        self._bump()
        return True

    @exposed
    def snap(self, cid, start, end):
        c = db.get_clip(int(cid))
        data = transcribe.load(db.get_interview(c["interview_id"])["workdir"])
        s, e = transcribe.snap(data, float(start), float(end))
        return [s, e]

    @exposed
    def auto_match(self, cid):
        if not self._cfg.get("gameplay_dir"):
            raise RuntimeError("Set your 2K footage folder in Settings first.")
        c = db.get_clip(int(cid))
        if c.get("gameplay") and parts.partner(c) and not c.get("own_match"):
            c = dict(c, part=0)          # a fresh look, not just whatever the other part has
        g = pipeline.match_gameplay(self._cfg, c)
        if not g and parts.off_limits(self._cfg, c):
            raise RuntimeError(f"There's no other capture of {twokbin.matchup(c)}, and the other part has the one there "
                               "is. Change the match, choose a file, or send this part to the 2K bin.")
        if not g:
            raise RuntimeError("No capture matched. Name files after the matchup, like “Ventura vs Hogan.mp4”.")
        db.update_clip(int(cid), framing="split")
        parts.update(int(cid), gameplay=g, gameplay_pinned=0)
        return Path(g).name

    @exposed
    def choose_gameplay(self, cid):
        files = self._dialog("open", allow_multiple=False, file_types=VIDEO_TYPES,
                             directory=self._cfg.get("gameplay_dir") or "")
        if not files:
            return ""
        db.update_clip(int(cid), framing="split")
        parts.update(int(cid), gameplay=files[0], gameplay_pinned=1)
        return Path(files[0]).name

    @exposed
    def render_clip(self, cid):
        cid = int(cid)
        with self._lock:
            if self._busy:
                raise RuntimeError(f"{self._label} is still running. Press Stop first, or wait for it.")
        c = db.get_clip(cid)
        if c["framing"] == "split" and c.get("own_match") and parts.partner(c) \
                and not (c.get("gameplay") and Path(c["gameplay"]).exists()) and not parts.pick(self._cfg, c):
            raise RuntimeError(f"Part {c['part']} needs a 2K capture of its own. Choose a file, change the match, "
                               "send it to the 2K bin, or switch it to Face only.")
        if c["status"] not in ("rendered", "scheduled", "posted"):
            db.update_clip(cid, status="approved")

        def job():
            self._step("render", "active")
            pipeline.render_clip(self._cfg, cid, self._log)
        return self._start("Rendering clip", ["render"], job)

    @exposed
    def preview_clip(self, cid):
        cid = int(cid)

        def job():
            self._step("preview", "active")
            pipeline.preview_clip(self._cfg, cid, self._log)
        return self._start("Making a quick preview", ["preview"], job)

    @exposed
    def split_clip(self, cid):
        """One long clip into Part 1 and Part 2. Returns both ids."""
        c = db.get_clip(int(cid))
        iv = db.get_interview(c["interview_id"])
        ids = parts.split(self._cfg, c, transcribe.load(iv["workdir"]))
        self._log(f"Split “{c['title']}” into two parts")
        self._bump()
        return list(ids)

    @exposed
    def unsplit_clip(self, cid):
        """Part 1 and Part 2 back into one clip. Videos already rendered for the parts are deleted."""
        cid, stale = parts.join(db.get_clip(int(cid)))
        for c in stale:
            p = Path(c["output_path"])
            for f in (p, p.with_suffix(".txt"), p.with_suffix(".cover.jpg")):
                try:
                    f.unlink(missing_ok=True)
                except OSError as e:
                    self._log(f"   couldn't delete {f.name} ({e.strerror}); you can delete it yourself")
        self._log(f"Put “{db.get_clip(cid)['title']}” back together as one clip")
        self._bump()
        return cid

    @exposed
    def part_matches(self, cid, each):
        """One 2K match across both parts, or a match each. Returns the parts to render again."""
        stale = parts.set_matches(self._cfg, db.get_clip(int(cid)), bool(each))
        self._bump()
        return stale

    @exposed
    def hook_options(self, cid):
        """Three opening lines to choose from, written from what's said in the clip."""
        c = db.get_clip(int(cid))
        iv = db.get_interview(c["interview_id"])
        return analyze.hooks(self._cfg, iv, c, transcribe.load(iv["workdir"]) or {"segments": []})

    @exposed
    def render_approved(self):
        def job():
            self._step("render", "active")
            pipeline.render_approved(self._cfg, self._log)
        return self._start("Rendering approved clips", ["render"], job)

    @exposed
    def make_proxy(self, iid):
        iv = db.get_interview(int(iid))

        def job():
            self._step("preview", "active")
            self._log(f"Making a preview copy of “{iv['title']}” for the player…")
            out = Path(iv["workdir"]) / "preview_proxy.mp4"
            encoder.run(self._cfg, lambda video: [
                "ffmpeg", "-y", "-v", "error", "-i", iv["source_path"], "-vf", "scale=-2:480,format=yuv420p",
                *video, "-g", "30", "-c:a", "aac", "-b:a", "96k", "-movflags", "+faststart", str(out)],
                self._log, kind="preview")
            self._log("   preview copy ready")
        return self._start("Preparing preview", ["preview"], job)

    # ── library ─────────────────────────────────────────────────────────────

    @exposed
    def library(self, which="to_post"):
        statuses = {"to_post": ["rendered"], "scheduled": ["scheduled"], "posted": ["posted"],
                    "all": ["rendered", "scheduled", "posted"]}.get(which, ["rendered"])
        posting.settle()
        clips = db.list_clips(statuses=statuses)
        if which == "scheduled":
            clips.sort(key=lambda c: c.get("scheduled_at") or "~")
        items = [{
            "id": c["id"], "interview_id": c["interview_id"], "title": c["title"],
            "interview": c["interview_title"], "rating": c["rating"], "status": c["status"],
            "length": c["end"] - c["start"], "framing": c["framing"],
            "scheduled_for": c["scheduled_for"], "posted_at": c["posted_at"], "views": c["views"],
            "caption": c["caption"], "thumb": self._thumb(c), "video": self._media(c["output_path"]),
            "missing": not (c["output_path"] and Path(c["output_path"]).exists()),
            "source_gone": not self._source_exists(c["interview_id"]),
            "game_off": self._game_off(c), "uploaded": bool(c.get("uploaded_at")),
        } for c in clips]
        every = db.list_clips(statuses=["rendered", "scheduled", "posted"])
        banked = sum(1 for c in every if c["status"] != "posted")
        per_week = max(1, len(self._cfg.get("post_days", [0, 2, 4])))
        posted = [c for c in every if c["status"] == "posted" and c["views"]]
        split = [c["views"] for c in posted if c["framing"] == "split"]
        plain = [c["views"] for c in posted if c["framing"] != "split"]
        return {"items": items, "banked": banked, "per_week": per_week,
                "runway_weeks": round(banked / per_week, 1),
                "ab": {"split": {"n": len(split), "avg": sum(split) // len(split) if split else 0},
                       "plain": {"n": len(plain), "avg": sum(plain) // len(plain) if plain else 0}}}

    def _source_exists(self, iid):
        iv = db.get_interview(iid)
        return bool(iv and iv["source_path"] and Path(iv["source_path"]).exists())

    # ── 2K bin ──────────────────────────────────────────────────────────────

    @exposed
    def bin_list(self):
        return {"groups": twokbin.groups(self._cfg), "folder": self._cfg.get("gameplay_dir") or "",
                "speed": float(self._cfg.get("gameplay_speed", 2.0) or 2.0)}

    @exposed
    def bin_add(self, cid):
        """Send a clip from Review to the 2K bin."""
        twokbin.add([int(cid)])
        self._bump()
        return twokbin.matchup(db.get_clip(int(cid)))

    @exposed
    def bin_remove(self, ids):
        twokbin.take_out(ids)
        self._bump()
        return True

    @exposed
    def bin_matchup(self, ids, text):
        label = twokbin.set_matchup(ids, text)
        self._bump()
        return label

    @exposed
    def bin_unmatch(self, ids, to_ids=None, names=""):
        """Take a recording off a matchup, and optionally say which one it really is."""
        with self._lock:
            if self._busy:
                raise RuntimeError(f"{self._label} is still running, and it may be using that recording. Try again when it's done.")
        old, new = twokbin.unmatch(self._cfg, ids, to_ids, names or "")
        self._log(f"Took {old} off its clips" + (f" and renamed it {new}" if new != old else ""))
        self._bump()
        return new

    @exposed
    def bin_attach(self, ids):
        files = self._dialog("open", allow_multiple=False, file_types=VIDEO_TYPES,
                             directory=self._cfg.get("gameplay_dir") or "")
        if not files:
            return ""
        path = files[0]

        def job():
            used = twokbin.attach(self._cfg, ids, path, self._log)
            self._log(f"✓ Attached {Path(used).name} to {len(ids)} clip{'s' if len(ids) != 1 else ''}")
        self._start("Attaching 2K capture", [], job)
        return Path(path).name

    @exposed
    def obs_record(self, ids):
        """Start an OBS recording for this matchup. When it stops, it's attached to these clips."""
        ids = [int(i) for i in ids]
        if self._session.on:
            raise RuntimeError("A recording session is running. Record from there, or end it first.")
        group = next((g for g in twokbin.groups(self._cfg) if {c["id"] for c in g["clips"]} & set(ids)), None)
        if not group:
            raise ValueError("Those clips aren't in the 2K bin any more.")
        self._recorder.start([c["id"] for c in group["clips"]], group["matchup"], group["need_seconds"],
                             self._recorded, self._record_failed)
        self._log(f"● Recording {group['matchup']} in OBS")
        self._bump()
        return group["matchup"]

    @exposed
    def obs_stop(self):
        if self._session.on:
            self._session.press("stop")
        else:
            self._recorder.stop()
        return True

    # a recording session: every matchup in the bin, one after another

    def _session_recording(self, s):
        if not s or s["recording"] is None:
            return None
        g = s["current"] or {"matchup": "a match", "ids": [], "need": 0}
        return {"matchup": g["matchup"], "ids": g["ids"], "need": g["need"], "seconds": s["recording"]}

    @exposed
    def session_start(self):
        if self._recorder.now:
            raise RuntimeError("A recording is already running. Stop it first.")

        def following(skip):
            return next((g for g in twokbin.groups(self._cfg)
                         if not g["capture"] and not {c["id"] for c in g["clips"]} & skip), None)

        def say(title, text):
            threading.Thread(target=remind.notify, args=(title, text), daemon=True).start()
        self._session.start(following, self._session_save, self._session_undo, say)
        self._log(f"● Recording session: {self._session.left + 1} to record, starting with "
                  f"{self._session.current['matchup']}")
        self._bump()
        return True

    def _session_save(self, group, path, seconds):
        try:
            return self._attach_recording([c["id"] for c in group["clips"]], group["matchup"], path, seconds)
        finally:
            self._bump()

    def _session_undo(self, group, saved, original):
        """Redo: take the last capture off its clips. The app's own copy goes, so a bad take isn't
        picked up later; the file OBS made is left alone."""
        for c in group["clips"]:
            now = db.get_clip(c["id"])
            if now and saved and now["gameplay"] == saved:
                parts.update(c["id"], gameplay="", gameplay_pinned=0)
        if saved and Path(saved).exists() and not gameplay.same_file(saved, original):
            try:
                if Path(original).exists():
                    Path(saved).unlink()
                else:                                # it was renamed where it was: give it OBS's name back
                    Path(saved).rename(original)
            except OSError:
                self._log(f"   {Path(saved).name} is open in another app, so the bad take is still in your 2K folder. "
                          "Delete it, or it'll be matched again.")
        self._log(f"Recording {group['matchup']} again")
        self._bump()

    @exposed
    def session_press(self, what):
        self._session.press(what)
        self._bump()
        return True

    def _recorded(self, ids, matchup, path, seconds):
        """Runs when OBS has finished the file, however the recording was stopped."""
        try:
            self._attach_recording(ids, matchup, path, seconds)
        except Exception as e:
            self._log(f"✗ Recorded {matchup}, but couldn't attach it: {e}. The file is {path}")
        finally:
            self._bump()

    def _attach_recording(self, ids, matchup, path, seconds):
        """Give a finished recording to its clips. Returns the file they use, or "" if they've gone."""
        path = twokbin.name_recording(self._cfg, matchup, path, self._log)
        still = [i for i in ids if (db.get_clip(i) or {}).get("status") == twokbin.STATUS]
        if not still:
            self._log(f"Recorded {matchup}, but its clips left the 2K bin meanwhile. The file is {path}")
            return ""
        used = twokbin.attach(self._cfg, still, path, self._log)
        self._log(f"✓ Recorded {matchup} ({util.ts(seconds)}) and attached {Path(used).name}")
        need = max(c["end"] - c["start"] + parts.seconds_after(c) for c in map(db.get_clip, still)) \
            * float(self._cfg.get("gameplay_speed", 2.0) or 2.0)
        if seconds < need:
            self._log(f"   ⚠ The longest clip needs {util.ts(need)}, so this one will run out. Record another "
                      "of the same matchup and the app joins them.")
        return used

    def _record_failed(self, matchup, error):
        self._log(f"✗ Recording {matchup} stopped: {error}")
        self._bump()

    @exposed
    def save_obs_password(self, text):
        obs.save_password(text or "")
        return "OBS password saved" if (text or "").strip() else "OBS password cleared"

    @exposed
    def bin_render_ready(self):
        """Render every clip in the bin that has a capture."""
        ids = twokbin.ready(self._cfg)
        if not ids:
            raise RuntimeError("No clip in the bin has a capture yet.")
        return self._start_bin_render(ids, True)

    @exposed
    def bin_render(self, ids, with_2k=True):
        ids = [int(i) for i in ids]
        if with_2k:
            missing = [i for i in ids if not twokbin.capture_for(self._cfg, db.get_clip(i))]
            if missing:
                raise RuntimeError("Attach a 2K capture first, or use Render without 2K.")
        return self._start_bin_render(ids, with_2k)

    def _start_bin_render(self, ids, with_2k):
        def job():
            self._step("render", "active")
            done = []
            for cid in ids:
                c = db.get_clip(cid)
                if c["status"] == "rejected":
                    continue
                was = c["status"]
                if with_2k is None and was != twokbin.STATUS:
                    pass                    # an approved clip: render it the way it's set up
                elif with_2k or with_2k is None:
                    db.update_clip(cid, status="approved", framing="split",
                                   gameplay=twokbin.capture_for(self._cfg, c))
                else:
                    db.update_clip(cid, status="approved", framing="face", gameplay="")
                try:
                    pipeline.render_clip(self._cfg, cid, self._log)
                    done.append(cid)
                except jobs.Cancelled:
                    db.update_clip(cid, status=was)
                    raise
                except Exception as e:      # keep it in the bin and carry on with the rest
                    db.update_clip(cid, status=was)
                    self._log(f"✗ render failed for “{c['title']}”: {e}")
            if done:
                self._log(f"★ Rendered {len(done)} clip{'s' if len(done) != 1 else ''}. They're in Library.")
            if len(done) < len(ids):
                raise RuntimeError("Some clips didn't render; they're still where they were.")
        return self._start("Rendering this week's clips" if with_2k is None else "Rendering from the 2K bin", ["render"], job)

    @exposed
    def post_text(self, cid):
        return render.post_text(db.get_clip(int(cid)))

    @exposed
    def schedule(self, cid):
        slot = posting.label(posting.schedule(self._cfg, cid))
        self._log(f"Slotted for {slot}. Set the same time in TikTok Studio when you upload.")
        return slot

    @exposed
    def mark_posted(self, cid):
        db.update_clip(int(cid), status="posted",
                       posted_at=dt.datetime.now().isoformat(timespec="minutes"))
        return True

    @exposed
    def unpost(self, cid):
        db.update_clip(int(cid), status="rendered", posted_at="", scheduled_for="", scheduled_at="",
                       uploaded_at="")
        return True

    # ── the week ahead ──────────────────────────────────────────────────────

    @exposed
    def week(self):
        posting.settle()
        w = planner.week(self._cfg)
        w["slots"] = [{
            "at": at.isoformat(timespec="minutes"), "day": at.strftime("%a %b %d").replace(" 0", " "),
            "time": at.strftime("%I:%M %p").lstrip("0"), "state": state, "matchup": matchup,
            "clip": c and {"id": c["id"], "title": c["title"], "speaker": c.get("speaker") or "",
                           "interview": c["interview_title"], "length": c["end"] - c["start"], "part": c.get("part") or 0,
                           "thumb": self._thumb(c)},
        } for at, state, c, matchup in w["slots"]]
        return w

    @exposed
    def week_render(self):
        """Render the clips this week is waiting on that have everything they need."""
        ids = planner.week(self._cfg)["todo"]["render"]
        if not ids:
            raise RuntimeError("Nothing this week is waiting to render.")
        return self._start_bin_render(ids, None)

    # ── TikTok stats ────────────────────────────────────────────────────────

    @exposed
    def stats_open(self):
        """Pick a TikTok Studio export and see which posted clips it covers. Saves nothing yet."""
        picked = self._dialog("open", allow_multiple=False,
                              file_types=("TikTok stats (*.xlsx;*.csv;*.zip)", "All files (*.*)"), directory="")
        if not picked:
            return None
        posting.settle()
        return dict(tiktokstats.match(tiktokstats.read(picked[0])), file=Path(picked[0]).name)

    @exposed
    def stats_save(self, matches):
        n = tiktokstats.save(matches)
        self._log(f"✓ Saved TikTok views for {n} clip{'s' if n != 1 else ''}")
        self._bump()
        return n

    # ── posting desk ────────────────────────────────────────────────────────

    def _desk_item(self, c):
        at = c.get("scheduled_at") or ""
        far = bool(at) and dt.datetime.fromisoformat(at) - dt.datetime.now() > dt.timedelta(days=10)
        late = bool(at) and dt.datetime.fromisoformat(at) <= dt.datetime.now()
        return {"id": c["id"], "title": c["title"], "interview": c["interview_title"], "status": c["status"],
                "slot": c["scheduled_for"], "at": at, "far": far, "late": late,
                "uploaded": bool(c.get("uploaded_at")), "caption": c.get("caption") or "",
                "hashtags": c.get("hashtags") or "", "text": render.post_text(c),
                "path": str(Path(c["output_path"])) if c.get("output_path") else "",
                "video": self._media(c.get("output_path") or ""), "thumb": self._thumb(c),
                "length": c["end"] - c["start"]}

    @exposed
    def desk(self):
        posting.settle()
        waiting = [c for c in db.list_clips(statuses=["rendered"]) if c.get("output_path")]
        waiting.sort(key=lambda c: (-c["rating"], c["id"]))
        return {"scheduled": [self._desk_item(c) for c in posting.queue()],
                "waiting": [self._desk_item(c) for c in waiting],
                "open_slots": len(posting.open_slots(self._cfg)), "limit": posting.CAPTION_LIMIT}

    @exposed
    def desk_fill(self):
        n = posting.fill(self._cfg)
        if n:
            self._log(f"Gave {n} clip{'s' if n != 1 else ''} a posting time this week")
        self._bump()
        return n

    @exposed
    def desk_move(self, cid, when):
        return posting.move(cid, when)

    @exposed
    def desk_uploaded(self, cid, on=True):
        """It's in TikTok's scheduler (or, with on=False, it isn't after all)."""
        c = db.get_clip(int(cid))
        if c["status"] != "scheduled":
            raise ValueError("Give the clip a posting time first, or use Posted it now.")
        db.update_clip(int(cid), uploaded_at=dt.datetime.now().isoformat(timespec="minutes") if on else "")
        return True

    @exposed
    def desk_unschedule(self, cid):
        db.update_clip(int(cid), status="rendered", scheduled_for="", scheduled_at="", uploaded_at="")
        return True

    @exposed
    def final_check(self, cid, force=False):
        return finalcheck.check(self._cfg, db.get_clip(int(cid)), bool(force))

    @exposed
    def fix_caption(self, cid, wrong, right):
        """Apply a spelling fix to the post caption."""
        c = db.get_clip(int(cid))
        new = {k: re.sub(re.escape(wrong), lambda m: right, c.get(k) or "", flags=re.I) for k in ("caption", "hashtags")}
        return self.update_clip(cid, new).get("data", False)

    @exposed
    def show_file(self, cid):
        """Open the folder with this clip's video selected, ready to drag into the browser."""
        path = Path(db.get_clip(int(cid))["output_path"])
        if not path.exists():
            raise RuntimeError("The video file was moved or deleted. Render it again.")
        if util.IS_WINDOWS:
            subprocess.Popen(f'explorer /select,"{path}"')
        else:
            util.open_path(path.parent)
        return True

    @exposed
    def backup_now(self):
        """Save a backup where the user picks. Returns the path, or "" if they cancelled."""
        picked = self._dialog("save", directory=str(Path.home() / "Documents"),
                              save_filename=backup.default_name(), file_types=("Zip files (*.zip)",))
        if not picked:
            return ""
        dest = Path(picked[0])
        if dest.suffix.lower() != ".zip":
            dest = dest.with_name(dest.name + ".zip")
        backup.make(dest)
        self._log(f"Backed up settings, lists and {len(db.list_clips())} clips to {dest}")
        return str(dest)

    @exposed
    def restore_backup(self):
        with self._lock:
            if self._busy:
                raise RuntimeError(f"{self._label} is still running. Wait for it, or press Stop, then restore.")
        picked = self._dialog("open", directory=str(backup.folder()),
                              file_types=("Shoot Clipper backups (*.zip)", "All files (*.*)"))
        if not picked:
            return None
        res = backup.restore(picked[0])
        self._cfg = config.load()
        self._bump()
        self._log(f"Restored {res['clips']} clips and {res['interviews']} interviews from {Path(picked[0]).name}. "
                  f"What you had before is saved as {Path(res['safety']).name} in the backups folder.")
        return res

    @exposed
    def encoder_info(self):
        return encoder.describe(self._cfg)

    @exposed
    def delete_clip(self, cid):
        """Take a rendered clip out of the Library: delete its video, caption file and cover,
        free its posting slot, and count it as rejected so it doesn't come back."""
        c = db.get_clip(int(cid))
        if not c:
            return False
        if c["status"] == "posted":
            raise ValueError("This clip is marked as posted. Use Undo first if you want to delete it.")
        out = c.get("output_path") or ""
        if out:
            p = Path(out)
            for f in (p, p.with_suffix(".txt"), p.with_suffix(".cover.jpg")):
                try:
                    f.unlink(missing_ok=True)
                except OSError as e:
                    raise RuntimeError(f"Couldn't delete {f.name}. Is it open in another app? ({e.strerror})")
        db.update_clip(int(cid), status="rejected", output_path="", scheduled_for="", scheduled_at="")
        self._bump()
        return True

    @exposed
    def set_views(self, cid, views):
        db.update_clip(int(cid), views=int(str(views).replace(",", "").strip() or 0))
        return True

    @exposed
    def save_cover(self, cid, t):
        """Save the frame at `t` seconds of a finished clip as its cover image, next to the
        video (TikTok and YouTube both let you upload a cover)."""
        c = db.get_clip(int(cid))
        video = Path(c.get("output_path") or "")
        if not video.exists():
            raise RuntimeError("Render the clip first.")
        cover = video.with_suffix(".cover.jpg")
        util.run(["ffmpeg", "-y", "-v", "error", "-ss", f"{max(0.0, float(t)):.3f}", "-i", str(video),
                  "-frames:v", "1", "-q:v", "2", str(cover)])
        db.update_clip(int(cid), cover=str(cover))
        return {"path": str(cover), "name": cover.name, "url": self._media(str(cover)), "t": float(t)}

    @exposed
    def spend(self):
        """Claude API spend this month and last, by job."""
        now = dt.datetime.now()
        this = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        last = (this - dt.timedelta(days=1)).replace(day=1)
        cur = db.usage_since(this.timestamp())
        both = db.usage_since(last.timestamp())
        prev = {k: (both[k][0] - cur.get(k, (0, 0))[0], both[k][1] - cur.get(k, (0, 0))[1]) for k in both}
        rows = sorted(({"kind": k, "calls": n, "cost": round(c, 3)} for k, (n, c) in cur.items()),
                      key=lambda r: -r["cost"])
        return {"month": now.strftime("%B"), "total": round(sum(c for _, c in cur.values()), 2),
                "calls": sum(n for n, _ in cur.values()), "by_kind": rows,
                "last_month": last.strftime("%B"), "last_total": round(sum(c for _, c in prev.values()), 2)}

    @exposed
    def support_log(self):
        """The recent log plus version details, as text to paste when reporting a problem."""
        import platform
        lines = []
        try:
            lines = applog.path().read_text(encoding="utf-8", errors="replace").splitlines()[-400:]
        except OSError:
            pass
        head = [f"Shoot Clipper {updater.version()} ({'installed' if updater.FROZEN else 'source'})",
                f"Windows: {platform.platform()}", f"Python: {platform.python_version()}",
                f"Model: {self._cfg.get('model')}, analysis: {self._cfg.get('analysis_mode')}, "
                f"transcribe: {self._cfg.get('transcribe_mode')}, whisper: {self._cfg.get('whisper_model')}",
                "-" * 60]
        return "\n".join(head + lines)

    @exposed
    def reminders(self, enable):
        msg = remind.set_enabled(bool(enable), ROOT)
        if enable:      # show one straight away, so you know what to look for
            remind.notify("Posting reminders are on", "You'll see a notification like this when a scheduled clip is due.")
        self._cfg["posting_reminders"] = bool(enable)
        config.save(self._cfg)
        return msg

    @exposed
    def open_clip_file(self, cid):
        c = db.get_clip(int(cid))
        if c.get("output_path") and Path(c["output_path"]).exists():
            util.open_path(c["output_path"])
        return True

    @exposed
    def open_folder(self, which="ready", iid=None):
        if which == "ready":
            util.open_path(pipeline.ready_dir(self._cfg))
        elif which == "data":
            util.open_path(config.APP_DIR)
        elif which == "backups":
            util.open_path(backup.folder())
        elif which == "workspace":
            util.open_path(self._cfg["workspace"])
        elif which == "game" and self._cfg.get("gameplay_dir"):
            util.open_path(self._cfg["gameplay_dir"])
        elif which == "interview" and iid:
            util.open_path(db.get_interview(int(iid))["workdir"])
        return True

    @exposed
    def copy_text(self, text):
        """Clipboard fallback for when the browser API is blocked."""
        if util.IS_WINDOWS:
            subprocess.run(["clip"], input=str(text).encode("utf-16le"), creationflags=util.NO_WINDOW)
            return True
        raise RuntimeError("Clipboard isn't available here.")

    # ── settings ────────────────────────────────────────────────────────────

    @exposed
    def save_settings(self, values):
        cfg = dict(self._cfg)
        for key, val in (values or {}).items():
            if key not in config.DEFAULTS:
                continue
            ref = config.DEFAULTS[key]
            try:
                if isinstance(ref, bool):
                    val = bool(val)
                elif isinstance(ref, int):
                    val = int(float(val))
                elif isinstance(ref, float):
                    val = float(val)
                elif isinstance(ref, list):
                    val = [int(x) for x in val]
                else:
                    val = str(val).strip()
            except (TypeError, ValueError):
                raise ValueError(f"“{val}” isn't a valid value for {key.replace('_', ' ')}.")
            cfg[key] = val
        if cfg["gameplay_speed"] <= 0:
            raise ValueError("2K speed has to be above zero.")
        config.save(cfg)
        self._cfg = config.load()
        self._bump()
        return self._cfg

    @exposed
    def set_theme(self, theme):
        if theme not in ("system", "light", "dark"):
            raise ValueError("Unknown theme")
        cfg = dict(self._cfg, theme=theme)
        config.save(cfg)
        self._cfg = cfg
        return theme

    @exposed
    def save_key(self, key):
        if not (key or "").strip():
            raise ValueError("Paste the key first.")
        msg = config.set_api_key(key)
        self._log(f"✓ API key saved. {msg}.")
        return msg

    def _check_update_bg(self):
        import time
        time.sleep(4)
        try:
            info = updater.check()
        except Exception as e:
            applog.write(f"Update check failed: {e}")
            return
        if info["available"]:
            self._update = info
            self._log(f"Update available: version {info['latest']}. Press Update in the bottom bar.")
            self._bump()

    @exposed
    def check_update(self):
        if not updater.FROZEN:
            raise RuntimeError("This copy runs from source. Updates come as a zip: use Install update.")
        info = updater.check()
        self._update = info if info["available"] else None
        return info

    @exposed
    def install_update(self):
        if not updater.FROZEN:
            return self._install_zip()
        info = self._update or updater.check()
        if not info["available"]:
            return f"You're on the newest version ({info['current']})."

        def job():
            self._log(f"Downloading version {info['latest']} ({info['size'] / 1e6:.0f} MB)…")
            setup = updater.download(info["url"], progress=self._set_progress)
            self._log("Installing. Shoot Clipper will close and reopen in a minute.")
            updater.run_installer(setup)
            if self._window:
                self._window.destroy()
            else:
                import os
                os._exit(0)
        self._start("Updating", [], job)
        return f"Downloading version {info['latest']}…"

    def _install_zip(self):
        if self._busy:
            raise RuntimeError("Wait for the current job to finish, then install the update.")
        picked = self._dialog("open", file_types=("Shoot Clipper update (*.zip)",))
        if not picked:
            return ""
        old, new = updater.apply_zip(picked[0])
        self._log(f"✓ Updated Shoot Clipper from {old} to {new}. Restarting…")
        threading.Thread(target=self._restart, daemon=True).start()
        return f"Updated to {new}. Restarting…"

    def _restart(self):
        import time
        time.sleep(1.5)
        launcher = updater.APP_DIR / "Launch Shoot Clipper.bat"
        if util.IS_WINDOWS and launcher.exists():
            # A fresh console runs the launcher. --wait gives this process time to exit
            # first, so pip can replace packages this app has loaded.
            subprocess.Popen([str(launcher), "--wait"], cwd=str(updater.APP_DIR),
                             creationflags=getattr(subprocess, "CREATE_NEW_CONSOLE", 0))
        if self._window:
            self._window.destroy()

    @exposed
    def choose_cookies_file(self):
        """Pick a cookies.txt exported from a browser signed in to YouTube."""
        res = self._dialog("open", allow_multiple=False, directory=str(Path.home() / "Downloads"),
                           file_types=("Cookie files (*.txt)", "All files (*.*)"))
        if not res:
            return ""
        head = Path(res[0]).read_text(encoding="utf-8", errors="replace")[:4000]
        if "youtube.com" not in head and "Netscape" not in head:
            raise ValueError("That doesn't look like a cookies.txt export. Use the “Get cookies.txt "
                             "LOCALLY” extension on youtube.com and pick the file it saves.")
        self._cfg["youtube_cookies_file"] = res[0]
        self._cfg["youtube_signin"] = "file"
        config.save(self._cfg)
        return res[0]

    @exposed
    def choose_folder(self, key):
        if key not in ("workspace", "gameplay_dir"):
            raise ValueError("Unknown folder setting")
        res = self._dialog("folder")
        return res[0] if res else ""

    @exposed
    def edit_data_file(self, name):
        allowed = {"names": config.NAMES_PATH, "fixes": config.FIXES_PATH,
                   "sources": config.SOURCES_PATH, "channels": config.APP_DIR / "channels.txt",
                   "old_school": config.APP_DIR / "old_school.txt",
                   "blocked": config.APP_DIR / "blocked_channels.txt", "log": applog.path()}
        if name not in allowed:
            raise ValueError("Unknown file")
        util.open_path(allowed[name])
        return True

    @exposed
    def autopilot(self, enable, time_text="16:00"):
        if not util.IS_WINDOWS:
            raise RuntimeError("Daily runs use Windows Task Scheduler.")
        if not enable:
            subprocess.run(["schtasks", "/Delete", "/TN", "ShootClipper Autopilot", "/F"],
                           capture_output=True, creationflags=util.NO_WINDOW)
            return "Daily run turned off."
        t = dt.datetime.strptime(time_text.strip(), "%H:%M").strftime("%H:%M")
        exe = Path(sys.executable)
        if updater.FROZEN:
            tr = f'"{exe}" --autopilot'
        else:
            pyw = exe.with_name("pythonw.exe")
            tr = f'"{pyw if pyw.exists() else exe}" "{ROOT / "autopilot.py"}"'
        p = subprocess.run(["schtasks", "/Create", "/SC", "DAILY", "/TN", "ShootClipper Autopilot",
                            "/TR", tr, "/ST", t, "/F"], capture_output=True, text=True,
                           creationflags=util.NO_WINDOW)
        if p.returncode != 0:
            raise RuntimeError((p.stderr or p.stdout or "Task Scheduler refused the task.").strip())
        return f"Make clips will run every day at {t}."
