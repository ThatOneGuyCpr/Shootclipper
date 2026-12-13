"""Which H.264 encoder to use: the graphics card's when it works, otherwise x264 on the CPU.

The graphics card encoders (AMD AMF, NVIDIA NVENC, Intel Quick Sync) are tried with a tiny test
encode the first time they're needed. If one fails partway through a real render, the render is
redone on the CPU and the card isn't used again until the app restarts.
"""
import subprocess
import threading

from . import util

CPU = {
    "final": ["-c:v", "libx264", "-preset", "medium", "-crf", "19", "-profile:v", "high"],
    "preview": ["-c:v", "libx264", "-preset", "veryfast", "-crf", "26"],
}
GPU = {
    "h264_amf": {
        "name": "AMD graphics card",
        "final": ["-c:v", "h264_amf", "-usage", "transcoding", "-quality", "quality",
                  "-rc", "cqp", "-qp_i", "18", "-qp_p", "20", "-profile:v", "high"],
        "preview": ["-c:v", "h264_amf", "-usage", "transcoding", "-quality", "speed",
                    "-rc", "cqp", "-qp_i", "27", "-qp_p", "29"],
    },
    "h264_nvenc": {
        "name": "NVIDIA graphics card",
        "final": ["-c:v", "h264_nvenc", "-preset", "p5", "-rc", "vbr", "-cq", "19", "-b:v", "0",
                  "-profile:v", "high"],
        "preview": ["-c:v", "h264_nvenc", "-preset", "p2", "-rc", "vbr", "-cq", "27", "-b:v", "0"],
    },
    "h264_qsv": {
        "name": "Intel graphics",
        "final": ["-c:v", "h264_qsv", "-preset", "slower", "-global_quality", "20", "-profile:v", "high"],
        "preview": ["-c:v", "h264_qsv", "-preset", "veryfast", "-global_quality", "28"],
    },
}

_lock = threading.Lock()
_found = None          # None = not checked yet, "" = none works, else an encoder name
_broken = set()


def _works(enc):
    try:
        p = subprocess.run(["ffmpeg", "-hide_banner", "-v", "error", "-f", "lavfi", "-i",
                            "color=black:s=320x240:r=30:d=0.5", "-pix_fmt", "yuv420p",
                            *GPU[enc]["final"], "-f", "null", "-"],
                           capture_output=True, timeout=30, creationflags=util.NO_WINDOW)
        return p.returncode == 0
    except Exception:
        return False


def detect():
    """The first graphics card encoder that passes a test encode, or ""."""
    global _found
    with _lock:
        if _found is None:
            try:
                listed = subprocess.run(["ffmpeg", "-hide_banner", "-encoders"], capture_output=True,
                                        text=True, timeout=20, creationflags=util.NO_WINDOW).stdout
            except Exception:
                listed = ""
            _found = next((e for e in GPU if f" {e} " in listed and _works(e)), "")
        return _found


def pick(cfg):
    if cfg.get("video_encoder", "auto") != "auto":
        return ""
    enc = detect()
    return "" if enc in _broken else enc


def describe(cfg):
    enc = detect()
    if cfg.get("video_encoder", "auto") != "auto":
        return "Using the processor (x264)." + (f" Your {GPU[enc]['name']} is available." if enc else "")
    if enc and enc not in _broken:
        return f"Using your {GPU[enc]['name']} ({enc})."
    if enc:
        return f"Your {GPU[enc]['name']} failed a render, so the processor is being used until you restart."
    return "No graphics card encoder worked on this PC, so the processor (x264) is used."


def run(cfg, build, log=None, kind="final", **kw):
    """Run an ffmpeg command built by build(video_args). Tries the graphics card first and
    redoes the encode on the CPU if the card fails."""
    enc = pick(cfg)
    if enc:
        try:
            return util.run(build(GPU[enc][kind]), **kw)
        except Exception as e:
            from . import jobs
            if isinstance(e, jobs.Cancelled):
                raise
            _broken.add(enc)
            if log:
                log(f"      the graphics card encoder failed ({str(e).strip().splitlines()[-1][:120]}); "
                    "redoing it on the processor")
    return util.run(build(CPU[kind]), **kw)
