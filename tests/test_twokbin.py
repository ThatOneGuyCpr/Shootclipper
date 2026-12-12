"""The 2K bin: clips wait for a capture, grouped by matchup, and render once one exists."""
import shutil
from pathlib import Path

import pytest

from clipper import db, ingest, pipeline, transcribe, twokbin
from clipper.api import Api
from conftest import needs_ffmpeg


def clip_rows(iid, specs):
    db.add_clips(iid, [dict({"start": 5.0, "end": 15.0, "rating": 5, "speaker": "Hulk Hogan"}, **s) for s in specs])
    return db.list_clips(iid)


@pytest.fixture
def interview(cfg, media):
    iid = ingest.add_local_file(cfg, str(media.interview), "None / unknown")
    iv = db.get_interview(iid)
    words = [{"w": f"w{i}", "s": 5 + i * 0.5, "e": 5.4 + i * 0.5} for i in range(60)]
    transcribe.save(iv["workdir"], {"duration": 40.0, "partial": False, "ranges": [[0, 40.0]],
                                    "segments": [{"start": 5, "end": 35, "text": "", "words": words}]}, "t")
    db.update_interview(iid, status="analyzed")
    return iid


def test_matchup_and_file_name():
    c = {"gameplay_hint": "Hulk Hogan, Jesse Ventura, Randy Savage", "speaker": "Hulk Hogan"}
    assert twokbin.matchup(c) == "Hulk Hogan vs Jesse Ventura"
    assert twokbin.file_name(twokbin.matchup(c)) == "Hulk Hogan vs Jesse Ventura.mp4"
    assert twokbin.matchup({"gameplay_hint": "", "speaker": "Kevin Nash"}) == "Kevin Nash vs anyone"
    assert twokbin.file_name("Kevin Nash vs anyone") == "Kevin Nash.mp4"


@needs_ffmpeg
def test_no_capture_sends_picked_clips_to_the_bin(cfg, interview, log, tmp_path):
    cfg.update(framing_mode="split when matched", gameplay_dir=str(tmp_path / "2K"), proofread_captions=False)
    (tmp_path / "2K").mkdir()
    clip_rows(interview, [{"title": "Bus fire", "gameplay_wrestlers": ["Hulk Hogan", "Jesse Ventura"]},
                          {"title": "Rib", "start": 16.0, "end": 26.0, "gameplay_wrestlers": ["Jesse Ventura", "Hulk Hogan"]}])
    outs = pipeline.auto_pick_and_render(cfg, interview, log)
    assert outs == []
    assert {c["status"] for c in db.list_clips(interview)} == {"needs_2k"}
    assert "needs Hulk Hogan vs Jesse Ventura in 2K" in log.text()
    groups = twokbin.groups(cfg)
    assert len(groups) == 1 and len(groups[0]["clips"]) == 2         # same pair, either order: one matchup
    assert groups[0]["capture"] == "" and groups[0]["need_seconds"] == 20


@needs_ffmpeg
def test_face_setting_renders_without_waiting(cfg, interview, log):
    cfg.update(framing_mode="split when matched", no_2k_match="face", proofread_captions=False)
    clip_rows(interview, [{"title": "Bus fire", "gameplay_wrestlers": ["Hulk Hogan", "Jesse Ventura"]}])
    assert len(pipeline.auto_pick_and_render(cfg, interview, log)) == 1
    assert twokbin.clips() == []


@needs_ffmpeg
def test_attaching_a_capture_copies_it_in_and_renders(cfg, interview, media, log, tmp_path):
    folder = tmp_path / "2K"
    folder.mkdir()
    cfg.update(gameplay_dir=str(folder), proofread_captions=False, find_match_end=False)
    rows = clip_rows(interview, [{"title": "Bus fire", "gameplay_wrestlers": ["Hulk Hogan", "Jesse Ventura"]}])
    twokbin.add([rows[0]["id"]])
    downloads = tmp_path / "Downloads"
    downloads.mkdir()
    recording = downloads / "WWE2K Recording 0412.MP4"
    shutil.copy(media.capture, recording)
    used = twokbin.attach(cfg, [rows[0]["id"]], recording, log)
    assert Path(used) == folder / "Hulk Hogan vs Jesse Ventura.mp4" and recording.exists()
    assert twokbin.groups(cfg)[0]["capture_name"] == "Hulk Hogan vs Jesse Ventura.mp4"
    outs = pipeline.go(cfg, log)                                      # Make clips renders what's ready
    assert len(outs) == 1 and Path(outs[0]).exists()
    c = db.get_clip(rows[0]["id"])
    assert c["status"] == "rendered" and c["framing"] == "split"
    assert twokbin.clips() == []


@needs_ffmpeg
def test_a_capture_saved_in_the_folder_is_picked_up_by_itself(cfg, interview, media, tmp_path):
    folder = tmp_path / "2K"
    folder.mkdir()
    cfg["gameplay_dir"] = str(folder)
    rows = clip_rows(interview, [{"title": "a", "gameplay_wrestlers": ["Hulk Hogan", "Jesse Ventura"]},
                                 {"title": "b", "start": 16.0, "end": 26.0, "gameplay_wrestlers": ["Jesse Ventura", "Hulk Hogan"]}])
    twokbin.add([r["id"] for r in rows])
    assert twokbin.ready(cfg) == []
    shutil.copy(media.capture, folder / "Hogan vs Ventura.mp4")
    assert sorted(twokbin.ready(cfg)) == sorted(r["id"] for r in rows)
    assert all(db.get_clip(r["id"])["gameplay"].endswith("Hogan vs Ventura.mp4") for r in rows)


def test_changing_the_matchup(cfg, tmp_path):
    iid = db.add_interview("t", workdir=str(tmp_path))
    rows = clip_rows(iid, [{"title": "a", "gameplay_wrestlers": ["Hulk Hogan", "Jesse Ventura"]}])
    twokbin.add([rows[0]["id"]])
    assert twokbin.set_matchup([rows[0]["id"]], "Randy Savage v. Ric Flair") == "Randy Savage vs Ric Flair"
    assert db.get_clip(rows[0]["id"])["gameplay_hint"] == "Randy Savage, Ric Flair"
    with pytest.raises(ValueError):
        twokbin.set_matchup([rows[0]["id"]], "  ")
    twokbin.take_out([rows[0]["id"]])
    assert db.get_clip(rows[0]["id"])["status"] == "suggested" and twokbin.clips() == []


def test_render_needs_a_capture_unless_without_2k(cfg, tmp_path):
    iid = db.add_interview("t", workdir=str(tmp_path))
    rows = clip_rows(iid, [{"title": "a", "gameplay_wrestlers": ["Hulk Hogan", "Jesse Ventura"]}])
    api = Api()
    api.bin_add(rows[0]["id"])
    assert api.poll(0)["data"]["bin"] == 1
    assert "Attach a 2K capture first" in api.bin_render([rows[0]["id"]])["error"]


def test_bin_clips_keep_their_video_through_cleanup(cfg, log, tmp_path):
    import os
    import time
    from clipper import cleanup
    wd = Path(cfg["workspace"]) / "interviews" / "x"
    wd.mkdir(parents=True)
    iid = db.add_interview("t", url="https://youtu.be/x", workdir=str(wd))
    old = time.time() - 40 * 86400
    for n in ("source.mp4", "transcript.json"):
        (wd / n).write_bytes(b"0" * 100)
        os.utime(wd / n, (old, old))
    db.update_interview(iid, source_path=str(wd / "source.mp4"), status="done")
    rows = clip_rows(iid, [{"title": "a"}])
    twokbin.add([rows[0]["id"]])
    cleanup.run(cfg, log)
    assert (wd / "source.mp4").exists()
    twokbin.take_out([rows[0]["id"]])
    cleanup.run(cfg, log)
    assert not (wd / "source.mp4").exists()


def test_review_hides_clips_whose_video_is_gone(cfg, tmp_path):
    keep, gone = tmp_path / "keep.mp4", tmp_path / "gone.mp4"
    keep.write_bytes(b"x")
    a = db.add_interview("Still here", workdir=str(tmp_path))
    b = db.add_interview("Cleaned up", workdir=str(tmp_path))
    db.update_interview(a, status="analyzed", source_path=str(keep))
    db.update_interview(b, status="done", source_path=str(gone))
    clip_rows(a, [{"title": "x"}])
    rows = clip_rows(b, [{"title": "y"}])
    db.update_clip(rows[0]["id"], status="rendered")
    api = Api()
    assert [i["title"] for i in api.review_list()["data"]] == ["Still here"]
    item = api.library("all")["data"]["items"][0]
    assert item["source_gone"] is True                 # Library still shows the finished clip
