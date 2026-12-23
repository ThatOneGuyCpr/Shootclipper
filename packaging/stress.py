"""Temporary: open and close the app's window over and over; say where it sticks."""
import faulthandler, os, subprocess, sys, tempfile, threading, time
from pathlib import Path
root = Path(__file__).resolve().parent.parent
kind, out = sys.argv[1], Path(sys.argv[2]).resolve(); out.parent.mkdir(exist_ok=True)
end, n, bad, slow = time.time() + 12 * 60, 0, 0, []
lines = []
while time.time() < end:
    n += 1
    t = Path(tempfile.gettempdir()) / f"t{n}.txt"
    try:
        r = subprocess.run([str(root / "dist/ShootClipper/ShootClipper.exe"), "--stress-one", str(t)], capture_output=True, text=True, timeout=90)
        text = t.read_text(errors="replace")
    except subprocess.TimeoutExpired:
        text = "KILLED\n" + t.read_text(errors="replace")
    if not text.startswith("OK"):
        bad += 1
        lines.append(f"--- run {n} stuck\n{text[:6000]}\n{r.stderr[-1500:]}")
    else:
        slow.append(float(text.split()[3])); last = text
    if n == 1: first = text.strip()[:200]
    s = sorted(slow) or [0]
    out.write_text(f"{kind}: {n} runs, {bad} stuck, shown after median {s[len(s)//2]:.1f} s, worst {s[-1]:.1f} s\nfirst {first}\nlast {last if slow else ''}\n" + "\n".join(lines[:4]), encoding="utf-8")
