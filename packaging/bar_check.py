"""Temporary: only the window steps of the rehearsal."""
import os, sys, tempfile, threading
from pathlib import Path
home = tempfile.mkdtemp()
for v in ("APPDATA", "USERPROFILE", "HOME"):
    os.environ[v] = home
os.environ["ANTHROPIC_API_KEY"] = "x"
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
out = Path(sys.argv[1]).resolve(); out.parent.mkdir(exist_ok=True)
from clipper import rehearsal
rehearsal.Rehearsal.flow = lambda self: self.step("open the app", self.open_app)
threading.Timer(200, lambda: (out.open("a").write("TIMED OUT\n"), os._exit(3))).start()
import ctypes, time
from clipper import winframe
def diag(self, window):
    user = winframe._load()[0]; hwnd = self.api._hwnd; notes = []
    real = winframe.action
    def noted(h, what):
        t = time.time(); down = bool(user.GetAsyncKeyState(1) & 0x8000)
        if mode[0] == "nc": real(h, what)
        elif mode[0] == "sys": user.PostMessageW(h, 0x112, 0xF000 + 3, 0)
        elif mode[0] == "sysmouse": user.PostMessageW(h, 0x112, 0xF000 + 3, 0); 
        notes.append(f"  action {what} down={down} at {t - t0[0]:.3f}")
    winframe.action = noted; mode = [""]; t0 = [0]
    def rect():
        r = winframe.RECT(); user.GetWindowRect(ctypes.c_void_p(hwnd), ctypes.byref(r)); return r.left, r.top, r.right, r.bottom
    window.evaluate_js("window.__m=[]; for (const t of ['mousedown','mouseup','pointerdown','pointercancel']) window.addEventListener(t, e => window.__m.push(t+' '+e.target.id+' '+e.clientX+','+e.clientY), true); 0")
    for m in ("nc", "sys"):
        for off in (1, 2, 3):
            mode[0] = m
            user.SetWindowPos(hwnd, None, 60, 80, 900, 600, 0x14); user.SetForegroundWindow(ctypes.c_void_p(hwnd)); time.sleep(.8)
            before = rect(); x, y = before[0] + 300, before[1] + off
            user.SetCursorPos(x, y); time.sleep(.4)
            t0[0] = time.time(); user.mouse_event(2, 0, 0, 0, 0); time.sleep(.3)
            for i in range(1, 13):
                user.SetCursorPos(x, y - 3 * i); time.sleep(.05)
            held = rect()
            user.mouse_event(4, 0, 0, 0, 0); time.sleep(.6)
            notes.append(f"{m} +{off}: {before} held {held} after {rect()} js {window.evaluate_js('window.__m.splice(0)')}")
    winframe.action = real
    user.PostMessageW(hwnd, 0x10, 0, 0)
    window.events.closed.wait(10)
    return "\n" + "\n".join(notes)
rehearsal.Rehearsal.title_bar = diag
rehearsal.Rehearsal.window = lambda self, w: time.sleep(6) or "skipped"
code = rehearsal.run(str(out), "x.mp4", home)
print(out.read_text(encoding="utf-8")); 
os._exit(code)
