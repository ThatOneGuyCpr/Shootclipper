"""The Windows rehearsal's own steps, run here with a fake Whisper and no window."""
from pathlib import Path

from clipper import db, rehearsal, transcribe

from conftest import needs_ffmpeg

SAMPLE = Path(__file__).resolve().parent.parent / "packaging" / "rehearsal" / "interview.mp4"


@needs_ffmpeg
def test_rehearsal_flow(cfg, claude, whisper, tmp_path, monkeypatch):
    claude.answers = rehearsal.answers()
    r = rehearsal.Rehearsal(SAMPLE, tmp_path / "r")
    monkeypatch.setattr(r, "transcript", lambda: "skipped (fake Whisper)")
    assert r.flow(), "\n".join(r.lines)
    assert {c["status"] for c in db.list_clips()} == {"posted", "scheduled", "suggested"}
    assert transcribe.load(db.get_interview(r.iid)["workdir"])["segments"]


@needs_ffmpeg
def test_rehearsal_reports_the_step_that_broke(cfg, claude, whisper, tmp_path):
    claude.answers = {k: v for k, v in rehearsal.answers().items() if k != "clips"}
    r = rehearsal.Rehearsal(SAMPLE, tmp_path / "r")
    assert not r.flow()
    assert r.lines[-1].startswith("FAIL make clips") and "no answer for a schema" in r.lines[-1]
