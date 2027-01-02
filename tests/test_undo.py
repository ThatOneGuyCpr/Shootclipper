"""Taking things back: unsplitting a story, and a 2K recording on the wrong matchup."""
import json
from pathlib import Path

import pytest

from clipper import db, gameplay, parts, pipeline, twokbin
from clipper.api import Api

from test_part_matches import story  # noqa: F401


def test_unsplit_gives_the_clip_back(cfg, story):                       # noqa: F811
    s = story.split()
    before = (s.get(s.a)["start"], s.get(s.b)["end"])
    title, caption = s.get(s.a)["title"], s.get(s.a)["caption"]
    assert title.endswith("(Part 1)")
    parts.update(s.a, gameplay=s.file("Ric Flair vs Arn Anderson.mp4"))
    assert Api().unsplit_clip(s.b)["data"] == s.a                      # from either part
    c = s.get(s.a)
    assert (c["start"], c["end"]) == before and not c["part"] and not c["part_group"] and s.get(s.b) is None
    assert c["title"] == title.replace(" (Part 1)", "") and not c["caption"].startswith("Part")
    assert caption == (f"Part 1: {c['caption']}" if c["caption"] else "Part 1") and c["gameplay"] and c["status"] == "suggested"
    assert "isn't split" in Api().unsplit_clip(s.a)["error"]
    again, _ = parts.split(cfg, c, __import__("test_parts").talk(200, stops=(100,)))     # and it can be split again
    assert s.get(again)["title"] == title


def test_unsplit_when_part_two_was_rejected_or_parts_are_rendered(cfg, story, tmp_path):      # noqa: F811
    s = story.split()
    whole = s.get(s.b)["end"]
    for i in (s.a, s.b):
        out = tmp_path / f"{i}.mp4"
        out.write_bytes(b"x")
        out.with_suffix(".txt").write_text("x")
        db.update_clip(i, status="rendered", output_path=str(out))
    db.update_clip(s.b, status="rejected")
    assert Api().unsplit_clip(s.a)["data"] == s.a
    c = s.get(s.a)
    assert c["end"] == whole and c["status"] == "suggested" and not c["output_path"]
    assert not list(tmp_path.glob(f"{s.a}.*")) and not list(tmp_path.glob(f"{s.b}.*"))


@pytest.mark.parametrize("status, says", [("scheduled", "Take it off the schedule"), ("posted", "can't be joined")])
def test_parts_that_are_out_stay_split(cfg, story, status, says):       # noqa: F811
    s = story.split()
    db.update_clip(s.a, status=status)
    assert says in Api().unsplit_clip(s.b)["error"] and s.get(s.b)["part"] == 2


@pytest.fixture
def mixup(cfg, tmp_path):
    """A Shawn Michaels match recorded on the Stevie Richards card."""
    folder = tmp_path / "2K"
    folder.mkdir()
    api = Api()
    api._cfg.update(cfg, gameplay_dir=str(folder))
    iid = db.add_interview("Shoot")

    class M:
        pass
    m = M()
    m.api, m.folder = api, folder
    m.stevie, m.shawn = db.add_clips(iid, [
        {"title": "a", "start": 0, "end": 70, "gameplay_wrestlers": ["Stevie Richards", "Raven"]},
        {"title": "b", "start": 0, "end": 70, "gameplay_wrestlers": ["Shawn Michaels", "Bret Hart"]}])
    twokbin.add([m.stevie, m.shawn])
    m.file = folder / "Stevie Richards vs Raven.mkv"
    m.file.write_bytes(b"shawn")
    m.cards = lambda: {g["matchup"]: g["capture_name"] for g in api.bin_list()["data"]["groups"]}
    assert m.cards() == {"Stevie Richards vs Raven": m.file.name, "Shawn Michaels vs Bret Hart": ""}
    return m


def test_move_it_to_the_match_it_really_is(mixup):
    m = mixup
    assert m.api.bin_unmatch([m.stevie], [m.shawn])["data"] == "Shawn Michaels vs Bret Hart.mkv"
    assert m.cards() == {"Stevie Richards vs Raven": "", "Shawn Michaels vs Bret Hart": "Shawn Michaels vs Bret Hart.mkv"}
    assert [f.name for f in m.folder.iterdir()] == ["Shawn Michaels vs Bret Hart.mkv"]
    # The right Stevie match, recorded afterwards, is picked up as usual.
    m.file.write_bytes(b"stevie")
    assert m.cards()["Stevie Richards vs Raven"] == m.file.name


def test_say_who_it_is(mixup):
    m = mixup
    (m.folder / "Goldberg vs Sting.mkv").write_bytes(b"x")
    assert m.api.bin_unmatch([m.stevie], None, "Goldberg vs Sting")["data"] == "Goldberg vs Sting 2.mkv"
    assert m.cards() == {"Stevie Richards vs Raven": "", "Shawn Michaels vs Bret Hart": ""}


def test_just_remove_it_and_it_stays_off(mixup):
    m = mixup
    assert m.api.bin_unmatch([m.stevie])["data"] == m.file.name and m.file.exists()
    assert m.cards()["Stevie Richards vs Raven"] == ""                  # not matched straight back by its name
    assert gameplay.siblings(str(m.folder), "x", db.get_clip(m.stevie), parts.avoid(m.api._cfg, db.get_clip(m.stevie))) == []
    assert "no recording" in m.api.bin_unmatch([m.stevie])["error"]
    better = m.folder / "Stevie Richards vs Raven 2.mkv"
    better.write_bytes(b"x")
    assert m.cards()["Stevie Richards vs Raven"] == better.name
    twokbin.attach(m.api._cfg, [m.stevie], m.file)                      # choosing it yourself still works
    assert m.cards()["Stevie Richards vs Raven"] == m.file.name
    assert parts.refused(db.get_clip(m.stevie)) == []


def test_finished_clips_follow_a_renamed_file(mixup):
    m = mixup
    done, = db.add_clips(db.get_clip(m.stevie)["interview_id"], [{"title": "c", "start": 0, "end": 70, "framing": "split"}])
    db.update_clip(done, status="rendered", gameplay=str(m.file))
    db.update_clip(done, made_with=json.dumps(pipeline.recipe(m.api._cfg, db.get_clip(done))))
    waiting, = db.add_clips(db.get_clip(done)["interview_id"], [{"title": "d", "start": 0, "end": 70}])
    db.update_clip(waiting, gameplay=str(m.file))
    m.api.bin_unmatch([m.stevie], [m.shawn])
    assert db.get_clip(waiting)["gameplay"] == ""                       # it only had it because of the wrong name
    c = db.get_clip(done)
    assert Path(c["gameplay"]).exists() and pipeline.changed_since_render(m.api._cfg, c) == []


def test_a_file_outside_the_2k_folder_isnt_renamed(mixup, tmp_path):
    m = mixup
    mine = tmp_path / "my video.mp4"
    mine.write_bytes(b"x")
    db.update_clip(m.stevie, gameplay=str(mine))
    assert m.api.bin_unmatch([m.stevie], [m.shawn])["data"] == "my video.mp4" and mine.exists()
    assert db.get_clip(m.shawn)["gameplay"] == str(mine)


def test_shared_parts_lose_it_together(cfg, story):                     # noqa: F811
    s = story.split()
    s.file("Ric Flair vs Arn Anderson.mp4")
    twokbin.add([s.a, s.b])
    assert twokbin.ready(cfg)
    twokbin.unmatch(cfg, [s.a, s.b])
    assert not twokbin.ready(cfg) and s.games() == ["", ""]


def test_not_while_something_is_rendering(mixup):
    mixup.api._busy, mixup.api._label = True, "Rendering"
    assert "still running" in mixup.api.bin_unmatch([mixup.stevie])["error"] and mixup.file.exists()
