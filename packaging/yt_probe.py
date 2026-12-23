"""Temporary: which YouTube clients hand out links that work, and when."""
import sys, time, urllib.request, re
from pathlib import Path
import yt_dlp
out = Path(sys.argv[1]); out.parent.mkdir(exist_ok=True); lines = [f"yt-dlp {yt_dlp.version.__version__}"]
def say(s):
    print(s, flush=True); lines.append(s); out.write_text("\n".join(lines) + "\n", encoding="utf-8")
class Log:
    def debug(self, m):
        if re.search(r"API JSON|ad |Sleep|variant", m): say("    . " + m[:200])
    def info(self, m): pass
    def warning(self, m): say("    ! " + m[:300])
    def error(self, m): say("    x " + m[:300])
FMT = "bv*[height<=1080][ext=mp4]+ba[ext=m4a]/b[height<=1080][ext=mp4]/b[height<=1080]/b"
def head(f):
    req = urllib.request.Request(f["url"], headers={**f.get("http_headers", {}), "Range": "bytes=0-1000"})
    try:
        return urllib.request.urlopen(req, timeout=20).status
    except urllib.error.HTTPError as e:
        return e.code
    except Exception as e:
        return repr(e)[:80]
for vid in ("d_TSAoeUZow", "cpYnYkcV_ek"):
    for client in ("default", "tv_samsung", "visionos", "web_safari", "tv_simply", "web_embedded"):
        say(f"{vid} {client}")
        try:
            with yt_dlp.YoutubeDL({"format": FMT, "logger": Log(), "verbose": True, "skip_download": True,
                                   "extractor_args": {"youtube": {"player_client": [client]}}}) as y:
                i = y.extract_info("https://www.youtube.com/watch?v=" + vid, download=False)
            t = time.time()
            fs = i.get("requested_formats") or [i]
            for f in fs:
                c = re.search(r"[?&]c=([^&]+)", f["url"])
                say(f"    {f['format_id']} {f.get('height')} {f['protocol']} c={c and c.group(1)} wait={(f.get('available_at') or 0) - t:.0f}")
            for later in (0, 5, 10, 20, 40):
                time.sleep(max(0, later - (time.time() - t)))
                codes = [head(f) for f in fs]
                say(f"    +{time.time() - t:.0f}s {codes}")
                if all(c == 206 for c in codes): break
        except Exception as e:
            say(f"    failed: {str(e)[:200]}")
        time.sleep(2)
