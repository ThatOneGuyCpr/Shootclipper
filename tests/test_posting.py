"""The posting desk: slots, uploads to TikTok's scheduler, and the final check."""
import datetime as dt
import subprocess

import pytest

from clipper import config, db, finalcheck, posting, remind
from clipper.api import Api

from conftest import needs_ffmpeg

SUNDAY = dt.datetime(2026, 12, 27, 14, 0)


def clips(*speakers, status="rendered"):
    iid = db.add_interview("Shoot")
    db.add_clips(iid, [{"title": f"{s} {k}", "speaker": s, "start": 0, "end": 70, "rating": 5 - k}
                       for k, s in enumerate(speakers)])
    out = db.list_clips(iid)
    for c in out:
        db.update_clip(c["id"], status=status, output_path="x.mp4")
    return sorted(out, key=lambda c: c["id"])


def test_filling_the_week(cfg):
    ids = [c["id"] for c in clips("Flair", "Flair", "Heenan", "Piper")]
    assert [s.strftime("%a") for s in posting.open_slots(cfg, SUNDAY)] == ["Mon", "Wed", "Fri"]
    assert posting.fill(cfg, SUNDAY) == 3
    got = {c["title"]: c["scheduled_for"][:3] for c in posting.queue()}
    # Best first, but not two Flair stories back to back.
    assert got == {"Flair 0": "Mon", "Heenan 2": "Wed", "Flair 1": "Fri"}
    assert db.get_clip(ids[3])["status"] == "rendered"
    assert posting.fill(cfg, SUNDAY) == 0


def test_uploaded_clips_become_posted_when_their_time_passes(cfg):
    a, b = clips("Flair", "Heenan")
    api = Api()
    assert "posting time first" in api.desk_uploaded(a["id"])["error"]
    posting.fill(cfg, SUNDAY)
    api.desk_uploaded(a["id"])
    tuesday = SUNDAY + dt.timedelta(days=2)
    assert [c["id"] for c, _ in remind.due(SUNDAY + dt.timedelta(days=4))] == [b["id"]]      # no nagging about a
    assert posting.settle(tuesday) == 1
    done = db.get_clip(a["id"])
    assert (done["status"], done["posted_at"]) == ("posted", "2026-12-28T19:30")
    assert posting.settle(tuesday + dt.timedelta(days=5)) == 0          # b was never uploaded
    api.unpost(a["id"])
    assert db.get_clip(a["id"])["uploaded_at"] == ""


def test_moving_a_clip(cfg):
    a, b = clips("Flair", "Heenan")
    posting.fill(cfg, SUNDAY)
    assert posting.move(a["id"], "2026-12-29T20:15", SUNDAY) == "Tue Dec 29 08:15 PM"
    with pytest.raises(ValueError, match="already has that time"):
        posting.move(b["id"], "2026-12-29T20:15", SUNDAY)
    with pytest.raises(ValueError, match="already passed"):
        posting.move(b["id"], "2026-12-20T20:15", SUNDAY)


def test_desk_lists_and_caption_fix(cfg, tmp_path):
    a, b = clips("Flair", "Heenan")
    out = tmp_path / "a.mp4"
    out.write_bytes(b"x")
    db.update_clip(a["id"], output_path=str(out), caption="Rick Flair and the boots", hashtags="#wrestling")
    api = Api()
    slot = dt.datetime.now() + dt.timedelta(days=12)
    posting.give_slot(a["id"], slot)
    d = api.desk()["data"]
    assert [c["id"] for c in d["scheduled"]] == [a["id"]] and d["scheduled"][0]["far"]
    assert [c["id"] for c in d["waiting"]] == [b["id"]]
    api.fix_caption(a["id"], "rick flair", "Ric Flair")
    assert db.get_clip(a["id"])["caption"] == "Ric Flair and the boots"
    assert out.with_suffix(".txt").read_text(encoding="utf-8") == "Ric Flair and the boots\n\n#wrestling"
    api.desk_unschedule(a["id"])
    assert db.get_clip(a["id"])["status"] == "rendered"


def make(path, video, audio, size="1080x1920", d=8):
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", f"testsrc2=s={size}:r=10:d={d}",
                    "-f", "lavfi", "-i", f"sine=f=300:d={d}", "-vf", video, "-af", audio, "-c:v", "libx264",
                    "-preset", "ultrafast", "-pix_fmt", "yuv420p", "-c:a", "aac", str(path)], check=True)


@needs_ffmpeg
def test_final_check_finds_real_problems(cfg, claude, tmp_path):
    claude.answers = {"problems": {"problems": [
        {"where": "post caption", "wrong": "Hogn", "right": "Hogan"},
        {"where": "post caption", "wrong": "never written", "right": "x"}]}}
    good, bad = tmp_path / "good.mp4", tmp_path / "bad.mp4"
    make(good, "null", "volume=6dB")
    make(bad, "drawbox=enable='between(t,2,4)':t=fill:color=black", "volume=enable='between(t,4,8)':volume=0", "720x1280")
    c = clips("Flair")[0]
    texts = lambda f: " | ".join(x["text"] for x in f)
    db.update_clip(c["id"], output_path=str(good), caption="Clean")
    assert finalcheck.check(cfg, db.get_clip(c["id"])) == []
    asked = len(claude.requests)
    assert finalcheck.check(cfg, db.get_clip(c["id"])) == [] and len(claude.requests) == asked      # remembered
    db.update_clip(c["id"], output_path=str(bad), caption="Hogn " + "x" * 2300)
    t = texts(finalcheck.check(dict(cfg, minute_rule=True), db.get_clip(c["id"])))
    for want in ("720x1280", "over a minute", "black for", "Silent for", "TikTok's limit", "“Hogn” should be “Hogan”"):
        assert want in t, t
    assert "never written" not in t
    db.update_clip(c["id"], output_path=str(tmp_path / "gone.mp4"))
    assert "missing" in texts(finalcheck.check(cfg, db.get_clip(c["id"])))


@needs_ffmpeg
def test_final_check_without_claude_still_checks_the_video(cfg, claude, tmp_path):
    claude.on_request = lambda b: ("__error__", 400, "Your credit balance is too low")
    good = tmp_path / "good.mp4"
    make(good, "null", "volume=6dB")
    c = clips("Flair")[0]
    db.update_clip(c["id"], output_path=str(good), caption="Clean")
    found = finalcheck.check(cfg, db.get_clip(c["id"]))
    assert [f["level"] for f in found] == ["note"] and "credit has run out" in found[0]["text"]
    assert not (config.APP_DIR / "finalcheck.json").exists() or \
        str(c["id"]) not in (config.APP_DIR / "finalcheck.json").read_text()


def test_part_two_never_gets_ahead(cfg):
    a, b = (c["id"] for c in clips("Flair", "Flair"))
    db.update_clip(a, part=1, part_group=a)
    db.update_clip(b, part=2, part_group=a)
    with pytest.raises(ValueError, match="Give Part 1 its time first"):
        posting.schedule(cfg, b, SUNDAY)
    assert posting.schedule(cfg, a, SUNDAY).strftime("%a") == "Mon"
    assert posting.schedule(cfg, b, SUNDAY).strftime("%a") == "Wed"
    with pytest.raises(ValueError, match="Move Part 2 first"):
        posting.move(a, "2026-12-31T19:30", SUNDAY)
    with pytest.raises(ValueError, match="has to be later"):
        posting.move(b, "2026-12-28T18:00", SUNDAY)
    # Part 1 taken off and put back on: it takes Part 2's place instead of landing after it.
    c, = clips("Piper")
    Api().desk_unschedule(a)
    posting.schedule(cfg, c["id"], SUNDAY)
    posting.schedule(cfg, a, SUNDAY)
    when = {i: db.get_clip(i)["scheduled_at"][:10] for i in (a, b, c["id"])}
    assert when == {c["id"]: "2026-12-28", a: "2026-12-30", b: "2027-01-01"}


def test_library_lists_scheduled_clips_by_date(cfg):
    clips("Flair", "Heenan", "Piper")
    posting.fill(cfg, SUNDAY)
    got = [i["scheduled_for"][:3] for i in Api().library("scheduled")["data"]["items"]]
    assert got == ["Mon", "Wed", "Fri"]
