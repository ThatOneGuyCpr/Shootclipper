"""Temporary: open and close the app's window over and over; say where it sticks."""
import faulthandler, os, subprocess, sys, tempfile, threading, time
from pathlib import Path
root = Path(__file__).resolve().parent.parent
if sys.argv[1] == "one":
    kind, trace = sys.argv[2], open(sys.argv[3], "w")
    home = tempfile.mkdtemp()
    for v in ("APPDATA", "USERPROFILE", "HOME"): os.environ[v] = home
    os.environ["ANTHROPIC_API_KEY"] = "x"
    sys.path.insert(0, str(root))
    faulthandler.dump_traceback_later(25, exit=True, file=trace)
    t0 = time.time()
    from clipper import server, winframe, jsruntime, ytdlp
    jsruntime.refresh_if_due = lambda log=None: None
    from clipper.api import Api
    api = Api(); _, port = server.start(api, 0)
    import webview
    w = webview.create_window("s", f"http://127.0.0.1:{port}/", js_api=api, width=1380, height=900)
    api._window = w
    if kind.startswith("bar"): winframe.attach(w, api)
    marks = []
    def drive(w):
        w.events.shown.wait(); marks.append(time.time() - t0)
        while not w.evaluate_js("!!document.querySelector('.rail-btn')"): time.sleep(.1)
        marks.append(time.time() - t0); w.destroy()
    webview.start(drive, w)
    faulthandler.cancel_dump_traceback_later()
    trace.write(f"OK {api._frame!r} shown {marks[0]:.1f} page {marks[1]:.1f} closed {time.time() - t0:.1f}\n"); trace.close()
    os._exit(0)
kind, out = sys.argv[1], Path(sys.argv[2]).resolve(); out.parent.mkdir(exist_ok=True)
end, n, bad, slow = time.time() + 12 * 60, 0, 0, []
lines = []
while time.time() < end:
    n += 1
    t = Path(tempfile.gettempdir()) / f"t{n}.txt"
    try:
        r = subprocess.run([sys.executable, __file__, "one", kind, str(t)], capture_output=True, text=True, timeout=60)
        text = t.read_text(errors="replace")
    except subprocess.TimeoutExpired:
        text = "KILLED\n" + t.read_text(errors="replace")
    if not text.startswith("OK"):
        bad += 1
        lines.append(f"--- run {n} stuck\n{text[:6000]}\n{r.stderr[-1500:]}")
    else:
        slow.append(float(text.split()[3])); last = text
    s = sorted(slow) or [0]
    out.write_text(f"{kind}: {n} runs, {bad} stuck, shown after median {s[len(s)//2]:.1f} s, worst {s[-1]:.1f} s\nlast {last if slow else ''}\n" + "\n".join(lines[:4]), encoding="utf-8")
