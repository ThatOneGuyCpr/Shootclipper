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
code = rehearsal.run(str(out), "x.mp4", home)
print(out.read_text(encoding="utf-8")); 
os._exit(code)
