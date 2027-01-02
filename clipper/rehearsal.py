"""A full dress rehearsal: the installed app makes real clips from a sample interview.

The release workflow installs the finished installer on a Windows machine and runs
    ShootClipper.exe --rehearse report.txt packaging\\rehearsal\\interview.mp4
Everything is real (yt-dlp download from a local link, Whisper, captions, rendering, the 2K
bin, the library, the desktop window) except Claude, which is fakeclaude.py, and YouTube.
Nothing is published if a step fails. app.py points the app at a throwaway settings folder
before this module is imported, so running it never touches a real library.
"""
import functools
import http.server
import subprocess
import threading
import time
import traceback
from pathlib import Path

from . import config, db, fakeclaude, transcribe, util

HAVE = "Johnny Thunder vs Rex Malone"          # a capture that's already in the 2K folder
NEED = "Johnny Thunder vs Duke Carver"         # one that isn't, so its clip goes to the bin


def _clip(title, start, end, rating, wrestlers):
    return {"title": title, "speaker": "Johnny Thunder", "start": start, "end": end, "rating": rating,
            "crossover": False, "hook": "Whose boots are these?", "context_card": "",
            "caption": f"{title} #wrestling", "hashtags": ["wrestling"], "framing": "face", "why": "Good story",
            "flags": [], "series": "", "repeat_of": 0, "split_at": 0, "timely": "", "gameplay_wrestlers": wrestlers}


def answers():
    """What the stand-in for Claude says to each kind of question."""
    return {
        "clips": {"interview": {"speakers": ["Johnny Thunder"], "summary": "Road stories.",
                                "copyright_risk": "low", "watermark": "none", "source_label": "2006 Interview"},
                  "clips": [_clip("The rain boots", 0.5, 66.0, 5, ["Johnny Thunder", "Rex Malone"]),
                            _clip("The chicken", 66.0, 133.0, 4, ["Johnny Thunder", "Duke Carver"]),
                            _clip("Too short", 20.0, 40.0, 5, ["Johnny Thunder", "Rex Malone"])]},
        "fixes": {"fixes": []},
        "problems": {"problems": []},
        "hooks": {"hooks": ["Who hid the boots?", "He was scared of chickens", "Rain boots in the main event"]},
        "found": {"found": False, "kind": "none", "first": -1, "last": -1, "what_follows": ""},
    }


class Rehearsal:
    def __init__(self, sample, folder):
        self.sample = Path(sample).resolve()
        self.folder = Path(folder)
        self.game = self.folder / "2K"
        self.game.mkdir(parents=True, exist_ok=True)
        self.lines = []
        self.report = None
        self.api = self.port = self.iid = None

    # ── helpers ─────────────────────────────────────────────────────────────

    def call(self, name, *args):
        out = getattr(self.api, name)(*args)
        assert "error" not in out, f"{name}: {out['error']}"
        return out["data"]

    def wait(self, what, limit=900):
        """Wait for the running job, and fail with the app's own error if it had one."""
        end = time.time() + limit
        while time.time() < end:
            p = self.call("poll")
            if not p["busy"]:
                assert not p["error"], f"{what}: {p['error']}\n{self.log()}"
                return
            time.sleep(0.3)
        raise AssertionError(f"{what} was still running after {limit} s\n{self.log()}")

    def log(self):
        return "\n".join(self.api._log_lines[-40:])

    def capture(self, label, seconds=20):
        path = self.game / f"{label}.mp4"
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i",
                        f"testsrc2=s=1280x720:r=30:d={seconds}", "-c:v", "libx264", "-preset", "ultrafast",
                        "-pix_fmt", "yuv420p", str(path)], check=True, creationflags=util.NO_WINDOW)
        return path

    def check_video(self, clip):
        path = Path(clip["output_path"])
        assert path.exists(), f"no video for “{clip['title']}”"
        info = util.probe(path)
        assert (info["width"], info["height"]) == (1080, 1920), info
        assert info["duration"] >= 60, f"only {info['duration']:.1f} s long"
        assert len(transcribe.load_audio(path)) > 50 * 16000, "the finished video has no sound"
        assert path.with_suffix(".txt").read_text(encoding="utf-8").strip(), "no caption file"
        return f"{path.name}, {info['duration']:.0f} s"

    def clips(self, status):
        return [c for c in db.list_clips() if c["status"] == status]

    # ── the steps, in order ─────────────────────────────────────────────────

    def open_app(self):
        from . import server
        from .api import Api
        cfg = config.load()
        cfg.update(workspace=str(self.folder / "workspace"), gameplay_dir=str(self.game), whisper_model="tiny",
                   analysis_mode="api", auto_clips=2, minute_rule=True)
        config.save(cfg)
        self.api = Api()
        _, self.port = server.start(self.api, 0)
        return f"port {self.port}"

    def add_link(self):
        web = http.server.ThreadingHTTPServer(("127.0.0.1", 0), functools.partial(
            _Quiet, directory=str(self.sample.parent)))
        web.handle_error = lambda *a: None       # yt-dlp hangs up early after looking at a file
        threading.Thread(target=web.serve_forever, daemon=True).start()
        self.capture(HAVE, 140)
        self.call("add_url", f"http://127.0.0.1:{web.server_address[1]}/{self.sample.name}", "None / unknown")
        self.iid = db.list_interviews()[0]["id"]
        return "queued"

    def make_clips(self):
        self.call("make_clips")
        self.wait("Make clips")
        iv = db.get_interview(self.iid)
        assert iv["status"] == "done", f"interview ended as {iv['status']}: {iv['error']}\n{self.log()}"
        got = {c["title"]: c["status"] for c in db.list_clips()}
        assert got == {"The rain boots": "rendered", "The chicken": "needs_2k", "Too short": "suggested"}, \
            f"{got}\n{self.log()}"
        return f"{len(got)} clips"

    def transcript(self):
        text = transcribe.text_between(transcribe.load(db.get_interview(self.iid)["workdir"]), 0, 134).lower()
        heard = [w for w in ("boots", "arena", "promoter", "chicken") if w in text]
        assert len(heard) >= 2, f"Whisper heard: {text[:300]}"
        return f"{len(text.split())} words, heard {', '.join(heard)}"

    def first_video(self):
        clip = self.clips("rendered")[0]
        assert clip["framing"] == "split" and HAVE in clip["gameplay"], f"used {clip['gameplay'] or 'no 2K'}"
        return self.check_video(clip)

    def two_k_bin(self):
        groups = self.call("bin_list")["groups"]
        assert [g["matchup"] for g in groups] == [NEED], groups
        self.capture(Path(groups[0]["file_name"]).stem, 140)
        self.call("bin_render", [c["id"] for c in groups[0]["clips"]])
        self.wait("Rendering from the 2K bin")
        clip = next(c for c in self.clips("rendered") if c["title"] == "The chicken")
        assert NEED in clip["gameplay"]
        return self.check_video(clip)

    def preview(self):
        clip = next(c for c in db.list_clips() if c["title"] == "Too short")
        assert len(self.call("hook_options", clip["id"])) == 3
        self.call("preview_clip", clip["id"])
        self.wait("Quick preview")
        assert self.call("clip_detail", clip["id"])["preview_url"], self.log()
        assert db.get_clip(clip["id"])["status"] == "suggested"
        return "10 seconds"

    def post(self):
        self.call("save_settings", {"post_days": [0, 1, 2, 3, 4, 5, 6]})
        assert self.call("desk_fill") == 2
        queue = self.call("desk")["scheduled"]
        assert len({c["slot"] for c in queue}) == 2, "two clips got the same slot"
        week = self.call("week")
        assert week["ready"] == 2, f"the week screen counts {week['ready']} ready, not 2"
        for c in queue:
            bad = [f["text"] for f in self.call("final_check", c["id"]) if f["level"] != "warn"]
            assert not bad, bad
        first, slot = queue[0]["id"], queue[0]["slot"]
        self.call("desk_uploaded", first)
        assert [c["uploaded"] for c in self.call("desk")["scheduled"]] == [False, True]
        assert len(self.call("library", "scheduled")["items"]) == 2
        self.call("mark_posted", first)
        self.call("set_views", first, 1234)
        assert self.call("library", "posted")["items"][0]["views"] == 1234
        return slot

    def window(self, window):
        """Click through every screen of the real window and collect script errors."""
        def js(code):
            return window.evaluate_js(code)
        end = time.time() + 60
        while time.time() < end and not js("!!document.querySelector('.rail-btn')"):
            time.sleep(0.5)
        js("window.__errs = []; window.addEventListener('error', e => window.__errs.push(e.message));"
           "window.addEventListener('unhandledrejection', e => window.__errs.push(String(e.reason))); 0")
        seen = js("[...document.querySelectorAll('.rail-btn[data-view]')].map(b => b.dataset.view)")
        assert seen and len(seen) >= 5, f"screens found: {seen}"
        for view in seen:
            js(f"document.querySelector('.rail-btn[data-view={view}]').click(); 0")
            time.sleep(1.5)
            size = js(f"(() => {{ const v = document.querySelector('#view-{view}');"
                      " return v && !v.hidden ? v.innerText.trim().length : -1; })()")
            assert size and size > 20, f"the {view} screen came up empty ({size})"
        errs = js("window.__errs")
        assert not errs, f"script errors: {errs}"
        return ", ".join(seen)

    def title_bar(self, window):
        """Work the app's own title bar with a real mouse, the way you would."""
        import ctypes

        from . import winframe
        user, hwnd = ctypes.WinDLL("user32"), ctypes.c_void_p(self.api._hwnd)
        assert self.api._frame == "native", f"the bar isn't in use ({self.api._frame!r})\n{self.log()}"

        def js(code):
            return window.evaluate_js(code)

        def rect():
            r = winframe.RECT()
            user.GetWindowRect(hwnd, ctypes.byref(r))
            return r.left, r.top, r.right, r.bottom

        def page_top():
            p = winframe.POINT(0, 0)
            user.ClientToScreen(hwnd, ctypes.byref(p))
            return p.y

        def until(what, check, limit=8):
            end = time.time() + limit
            while time.time() < end:
                if check():
                    time.sleep(0.5)             # let the animation finish
                    return
                time.sleep(0.1)
            shot = self.shot("failed")
            raise AssertionError(f"{what}: window at {rect()}, page top {page_top()}, {shot}")

        def mouse(x, y, *buttons):
            user.SetCursorPos(int(x), int(y))
            time.sleep(0.15)
            for b in buttons:
                user.mouse_event(b, 0, 0, 0, 0)
                time.sleep(0.05)

        def drag(x, y, dx, dy):
            mouse(x, y, 2)
            for i in range(1, 11):
                mouse(x + dx * i / 10, y + dy * i / 10)
            user.mouse_event(4, 0, 0, 0, 0)

        def click_button(name):
            r = js(f"(() => {{ const r = document.querySelector('[data-win={name}]').getBoundingClientRect();"
                   " return [r.x + r.width / 2, r.y + r.height / 2].map(v => v * devicePixelRatio); })()")
            left = winframe.POINT(0, 0)
            user.ClientToScreen(hwnd, ctypes.byref(left))
            mouse(left.x + r[0], left.y + r[1], 2, 4)

        user.SetWindowPos(hwnd, None, 60, 40, 900, 600, 0x14)
        user.SetForegroundWindow(hwnd)
        time.sleep(1)
        start = rect()
        assert page_top() == start[1], f"a strip is left above the page: {page_top()} vs {start[1]}"
        self.shot("normal")
        for name, x, want in (("left", start[0] + 2, 10), ("right", start[2] - 3, 11)):
            hit = user.SendMessageW(hwnd, 0x84, 0, (start[1] + 300) << 16 | x)
            assert hit == want, f"the {name} edge doesn't resize (hit {hit})"
        x, y = start[0] + 300, start[1] + 17

        drag(x, y, 40, 30)
        until("Dragging the bar", lambda: rect()[:2] == (start[0] + 40, start[1] + 30))
        moved = rect()
        assert moved[2] - moved[0] == start[2] - start[0] and moved[3] - moved[1] == start[3] - start[1], moved

        drag(moved[0] + 300, moved[1] + 1, 0, -20)
        until("Dragging the top edge", lambda: rect()[1] < moved[1] - 10 and rect()[3] == moved[3])
        before = rect()

        mouse(before[0] + 300, before[1] + 17, 2, 4, 2, 4)
        until("Double-click to maximize", lambda: user.IsZoomed(hwnd))
        assert page_top() == 0, f"maximized page starts at {page_top()}"
        until("The restore icon", lambda: js("document.documentElement.classList.contains('maximized')"))
        self.shot("maximized")
        click_button("maximize")
        until("Restore", lambda: not user.IsZoomed(hwnd) and rect() == before)
        click_button("minimize")
        until("Minimize", lambda: user.IsIconic(hwnd))
        user.ShowWindow(hwnd, 9)
        until("Back from the taskbar", lambda: not user.IsIconic(hwnd) and rect() == before)
        assert page_top() == before[1]
        click_button("maximize")
        until("Maximize", lambda: user.IsZoomed(hwnd))
        click_button("maximize")
        until("Restore again", lambda: rect() == before)
        drag(before[0] + 300, before[1] + 17, -(before[0] + 300), 200)
        until("Snapping to the left half", lambda: rect()[3] - rect()[1] > 650 and rect()[2] < before[2] - 100)
        self.shot("snapped")
        click_button("close")
        assert window.events.closed.wait(10), "Close didn't close the window"
        return "drag, resize, maximize, minimize, restore, snap, close"

    def shot(self, name):
        """A picture of the screen beside the report, for looking at a failure."""
        path = Path(self.report).with_name(f"{Path(self.report).stem}-{name}.png")
        subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "gdigrab", "-i", "desktop", "-frames:v", "1", str(path)],
                       creationflags=util.NO_WINDOW)
        return path.name

    # ── running ─────────────────────────────────────────────────────────────

    def step(self, name, fn):
        start = time.time()
        try:
            self.lines.append(f"ok   {name}: {fn()} ({time.time() - start:.0f} s)")
            return True
        except Exception:
            self.lines.append(f"FAIL {name}\n{traceback.format_exc()}")
            return False
        finally:
            if self.report:          # after every step, so a hang shows where it stopped
                Path(self.report).write_text("\n".join(self.lines) + "\n", encoding="utf-8")

    def flow(self):
        """Every step but the window. Stops at the first failure, since each builds on the last."""
        return all(self.step(n, f) for n, f in (
            ("open the app", self.open_app), ("add a link", self.add_link), ("make clips", self.make_clips),
            ("transcript", self.transcript), ("finished video", self.first_video), ("2K bin", self.two_k_bin),
            ("quick preview", self.preview), ("post", self.post)))


class _Quiet(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *a):
        pass


def run(out_path, sample, folder):
    """Called by app.py. Returns the exit code."""
    import os
    fake = fakeclaude.FakeClaude()
    fake.answers = answers()
    os.environ["ANTHROPIC_BASE_URL"] = f"http://127.0.0.1:{fakeclaude.serve(fake).server_address[1]}"
    r = Rehearsal(sample, folder)
    r.report = out_path
    ok = r.flow()
    if ok:
        result = []

        def drive(window):
            # A cold start on a busy build machine can take a while (.NET, WebView2, virus scan).
            # pywebview's own limit is 20 seconds, and closing a window that isn't there yet does
            # nothing, so wait here; and if it never comes, say what every thread is doing.
            start = time.time()
            if not window.events.loaded.wait(180):
                import faulthandler
                with open(out_path, "a", encoding="utf-8") as f:
                    f.write("FAIL the window didn't open in 3 minutes. What each thread was doing:\n")
                    f.flush()
                    faulthandler.dump_traceback(f, all_threads=True)
                os._exit(1)
            r.lines.append(f"     the window took {time.time() - start:.0f} s to open")
            try:
                result.append(r.step("desktop window", lambda: r.window(window)))
                result.append(r.step("title bar", lambda: r.title_bar(window)))
            finally:
                if not window.events.closed.is_set():
                    window.destroy()

        def open_window():
            import webview

            from . import winframe
            w = webview.create_window("Shoot Clipper rehearsal", f"http://127.0.0.1:{r.port}/", js_api=r.api,
                                      width=1380, height=900)
            r.api._window = w
            winframe.attach(w, r.api)
            webview.start(drive, w)
            return "closed cleanly"
        ok = r.step("open the window", open_window) and result == [True, True]
    r.lines.append("PASSED" if ok else "The rehearsal failed")
    Path(out_path).write_text("\n".join(r.lines) + "\n", encoding="utf-8")
    return 0 if ok else 1
