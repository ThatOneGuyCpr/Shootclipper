import os, sys, tempfile, time
from pathlib import Path
for v in ("APPDATA", "USERPROFILE", "HOME"): os.environ[v] = tempfile.mkdtemp()
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from clipper import config, db, search
Path("out").mkdir(exist_ok=True); f = open("out/bar.txt", "w", encoding="utf-8")
db.init(); cfg = config.load()
for t in ("CM Punk", "AJ Styles", "Goldberg", "Montreal Screwjob"):
    s = time.time()
    try:
        r = search.youtube(cfg, t)
        f.write(f"== {t}: {len(r)} in {time.time()-s:.1f}s\n" + "".join(f"  {c['duration']//60:4} min {c['views']:>9,} {c['channel'][:26]:26} {c['title'][:95]}\n" for c in r))
        for c in r[:2]: f.write(f"  captions: {str(search.mentions(c['url'], t, cfg))[:300]}\n")
    except Exception as e: f.write(f"== {t}: {e}\n")
    f.flush()
