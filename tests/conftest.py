"""Shared test setup.

Every test runs against a throwaway settings folder and workspace, a fake Claude API
server on localhost (so the real anthropic SDK builds and sends real requests), and small
videos generated with ffmpeg. Nothing touches the network or your real library.
"""
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

import pytest

# Point the app at a temp home BEFORE it is imported: config reads these at import time.
_HOME = Path(tempfile.mkdtemp(prefix="sc_tests_"))
for var in ("HOME", "USERPROFILE", "APPDATA", "LOCALAPPDATA"):
    os.environ[var] = str(_HOME)
os.environ.pop("ANTHROPIC_API_KEY", None)
os.environ["ANTHROPIC_BASE_URL"] = "http://127.0.0.1:9"      # nothing listens here; `claude` swaps in the fake
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from clipper import config, db, fakeclaude, jobs, ytdlp  # noqa: E402
from clipper.fakeclaude import FakeClaude  # noqa: E402

HAVE_FFMPEG = shutil.which("ffmpeg") is not None and shutil.which("ffprobe") is not None
needs_ffmpeg = pytest.mark.skipif(not HAVE_FFMPEG, reason="ffmpeg not installed")


def pytest_sessionfinish(session, exitstatus):
    shutil.rmtree(_HOME, ignore_errors=True)


@pytest.fixture(autouse=True)
def no_real_deno(monkeypatch):
    """Tests never download or run the real Deno. The one test of the download itself swaps in
    a fake _get, so this stubs only the network fetch and the startup refresh."""
    from clipper import jsruntime
    monkeypatch.setattr(jsruntime, "refresh_if_due", lambda log=None: None)
    real_get = jsruntime._get

    def offline(url, timeout):
        raise RuntimeError(f"tests don't download {url}")
    monkeypatch.setattr(jsruntime, "_get", offline)
    yield real_get


@pytest.fixture(autouse=True)
def clean_state(tmp_path, monkeypatch):
    """Empty library, default settings and a fresh workspace for every test."""
    jobs.reset()
    config.ensure_app_dir()
    for name in ("config.json", "dismissed.json", "captures.json", "run.lock"):
        try:
            (config.APP_DIR / name).unlink()
        except OSError:
            pass
    shutil.rmtree(config.APP_DIR / "backups", ignore_errors=True)
    db.init()
    with db._conn() as c:
        c.execute("DELETE FROM clips")
        c.execute("DELETE FROM interviews")
        c.execute("DELETE FROM usage")
    monkeypatch.setattr(config, "get_api_key", lambda: "sk-test")
    # No test may reach PyPI for a newer yt-dlp; test_ytdlp.py opts back in with a fake.
    monkeypatch.setattr(ytdlp, "update", lambda log=None, preview=False: None)
    monkeypatch.setattr(ytdlp, "update_if_due", lambda log=None: None)
    yield
    jobs.reset()


@pytest.fixture
def cfg(tmp_path):
    c = config.load()
    c["workspace"] = str(tmp_path / "workspace")
    Path(c["workspace"]).mkdir()
    c["open_folder_when_done"] = False
    c["minute_rule"] = False          # test media runs well under a minute
    config.save(c)
    return c


@pytest.fixture
def log():
    lines = []

    def write(msg):
        lines.append(str(msg))
    write.lines = lines
    write.text = lambda: "\n".join(lines)
    return write


# ── fake Claude ─────────────────────────────────────────────────────────────

@pytest.fixture
def claude(monkeypatch):
    fake = FakeClaude()
    server = fakeclaude.serve(fake)
    monkeypatch.setenv("ANTHROPIC_BASE_URL", f"http://127.0.0.1:{server.server_address[1]}")
    yield fake
    server.shutdown()
    server.server_close()


# ── media ───────────────────────────────────────────────────────────────────

def _ffmpeg(*args):
    subprocess.run(["ffmpeg", "-v", "error", "-y", *args], check=True)


@pytest.fixture(scope="session")
def media(tmp_path_factory):
    """Small generated videos, made once per run."""
    if not HAVE_FFMPEG:
        pytest.skip("ffmpeg not installed")
    d = tmp_path_factory.mktemp("media")
    interview = d / "interview.mp4"          # 40 s, 640x360, tone audio, no faces
    _ffmpeg("-f", "lavfi", "-i", "testsrc2=s=640x360:r=30:d=40", "-f", "lavfi", "-i", "sine=f=220:d=40",
            "-shortest", "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", "-c:a", "aac",
            str(interview))
    capture = d / "Hogan vs Ventura.mp4"     # 30 s stand-in for a 2K capture, no audio
    _ffmpeg("-f", "lavfi", "-i", "testsrc=s=640x360:r=30:d=30", "-c:v", "libx264", "-preset", "ultrafast",
            "-pix_fmt", "yuv420p", str(capture))
    short = d / "Hogan vs Ventura 2.mp4"     # 6 s, for chaining
    _ffmpeg("-f", "lavfi", "-i", "smptebars=s=640x360:r=30:d=6", "-c:v", "libx264", "-preset", "ultrafast",
            "-pix_fmt", "yuv420p", str(short))
    return SimpleNamespace(dir=d, interview=interview, capture=capture, short=short)


# ── fake Whisper ────────────────────────────────────────────────────────────

class FakeWhisper:
    """Says "word" twice a second for as long as the audio it is given. Records the length
    of every piece of audio it was asked to transcribe."""

    def __init__(self):
        self.asked = []            # seconds of audio per call

    def transcribe(self, audio, **kw):
        span = len(audio) / 16000.0
        self.asked.append(round(span, 1))

        def segments():
            t = 0.25
            while t + 2.0 <= span:
                words = [SimpleNamespace(word=f" w{int((t + k * 0.5) * 2)}", start=t + k * 0.5, end=t + k * 0.5 + 0.4)
                         for k in range(4)]
                yield SimpleNamespace(start=t, end=t + 2.0, text=" ".join(w.word.strip() for w in words),
                                      words=words)
                t += 2.0
        return segments(), SimpleNamespace(duration=span)


@pytest.fixture
def whisper(monkeypatch):
    from clipper import transcribe
    fake = FakeWhisper()
    monkeypatch.setattr(transcribe, "_model", lambda cfg, log, progress=None: (fake, "fake"))
    return fake
