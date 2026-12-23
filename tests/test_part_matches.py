"""Two-part clips: one 2K match across both parts, or a match each."""
from pathlib import Path

import pytest

from clipper import db, gameplay, parts, pipeline, render, twokbin
from clipper.api import Api

from conftest import needs_ffmpeg
from test_parts import one, talk


@pytest.fixture
def story(cfg, tmp_path):
    """A split story, an empty 2K folder, and helpers."""
    folder = tmp_path / "2K"
    folder.mkdir()
    cfg.update(gameplay_dir=str(folder), minute_rule=True)

    class Story:
        def split(self, **kw):
            data = talk(200, stops=(100,))
            self.iid, c = one(cfg, tmp_path, data, **kw)
            self.a, self.b = parts.split(cfg, c, data)
            return self

        def file(self, name):
            (folder / name).write_bytes(b"x")
            return str(folder / name)

        def get(self, i):
            return db.get_clip(i)

        def each(self, on=True, clip=None):
            return parts.set_matches(cfg, db.get_clip(clip or self.a), on)

        def games(self):
            return [Path(db.get_clip(i)["gameplay"]).name for i in (self.a, self.b)]
    return Story()


def test_one_match_runs_across_both(cfg, story):
    s = story.split()
    for n in ("", " 2", " 3"):
        s.file(f"Ric Flair vs Arn Anderson{n}.mp4")
    a, b = s.get(s.a), s.get(s.b)
    assert parts.pick(cfg, a) == parts.pick(cfg, b) != ""            # never two different ones by accident
    assert parts.seconds_after(a) == pytest.approx(100, abs=2)
    parts.update(s.b, gameplay=s.file("Ric Flair vs Arn Anderson 9.mp4"))
    assert s.games() == ["Ric Flair vs Arn Anderson 9.mp4"] * 2      # choosing for one sets both
    assert len(twokbin.add([s.a, s.b]) or twokbin.groups(cfg)) == 1


def test_a_match_each_never_repeats_the_other_parts(cfg, story):
    s = story.split()
    first = s.file("Ric Flair vs Arn Anderson.mp4")
    parts.update(s.a, gameplay=first)
    assert s.each() == []
    assert s.games() == ["Ric Flair vs Arn Anderson.mp4", ""]        # only one capture: Part 2 waits
    assert parts.seconds_after(s.get(s.a)) == 0                      # so Part 1 gets its own finish
    second = s.file("Ric Flair vs Arn Anderson 2.mp4")
    assert parts.pick(cfg, s.get(s.b)) == second
    assert gameplay.siblings(cfg["gameplay_dir"], first, s.get(s.a), second) == []      # nor as filler
    s.each(False)
    assert s.games() == ["Ric Flair vs Arn Anderson.mp4"] * 2
    assert parts.seconds_after(s.get(s.a)) > 90


def test_bin_gives_each_part_its_own_card(cfg, story):
    s = story.split()
    s.each()
    twokbin.add([s.b, s.a])
    other = db.add_clips(s.iid, [{"title": "x", "start": 0, "end": 70, "gameplay_wrestlers": ["Ric Flair", "Arn Anderson"]}])[0]
    twokbin.add([other])
    cards = {g["clips"][0]["id"]: g for g in twokbin.groups(cfg)}
    assert len(cards) == 3
    assert cards[s.b]["note"] == "Part 2 has its own match. Record a different one from Part 1's."
    assert cards[s.b]["file_name"] == "Ric Flair vs Arn Anderson 2.mp4" and not cards[other]["note"]
    assert cards[s.a]["need_seconds"] == pytest.approx(200, abs=4)   # its half only, at 2x
    # One recording turns up: Part 1 (and the other clip) can use it, Part 2 still waits.
    s.file("Ric Flair vs Arn Anderson.mp4")
    assert set(twokbin.ready(cfg)) == {s.a, other}
    s.file("Ric Flair vs Arn Anderson 2.mp4")
    assert set(twokbin.ready(cfg)) == {s.a, s.b, other}
    assert s.games()[0] != s.games()[1]


def test_a_different_matchup_for_part_two(cfg, story):
    s = story.split()
    s.file("Ric Flair vs Arn Anderson.mp4")
    hogan = s.file("Hulk Hogan vs Randy Savage.mp4")
    s.each()
    api = Api()
    api._cfg.update(cfg)
    assert api.bin_matchup([s.b], "Hulk Hogan vs Randy Savage")["data"]
    assert parts.pick(cfg, s.get(s.b)) == hogan and twokbin.matchup(s.get(s.a)) == "Ric Flair vs Arn Anderson"
    d = api.clip_detail(s.b)["data"]
    assert d["own_match"] and d["matchup"] == "Hulk Hogan vs Randy Savage"
    assert api.part_matches(s.b, False)["data"] == []
    assert twokbin.matchup(s.get(s.a)) == twokbin.matchup(s.get(s.b)) == "Hulk Hogan vs Randy Savage"


def test_auto_match_says_when_theres_no_second_capture(cfg, story):
    s = story.split()
    parts.update(s.a, gameplay=s.file("Ric Flair vs Arn Anderson.mp4"))
    s.each()
    api = Api()
    api._cfg.update(cfg)
    assert "no other capture of Ric Flair vs Arn Anderson" in api.auto_match(s.b)["error"]
    db.update_clip(s.b, framing="split")
    assert "Part 2 needs a 2K capture of its own" in api.render_clip(s.b)["error"]
    assert s.get(s.b)["status"] == "suggested"
    assert api.clip_detail(s.b)["data"]["own_next"] == ""
    s.file("Ric Flair vs Arn Anderson 2.mp4")
    assert api.clip_detail(s.b)["data"]["own_next"] == "Ric Flair vs Arn Anderson 2.mp4"


def test_switching_after_rendering_names_the_part_to_redo(cfg, story):
    s = story.split()
    parts.update(s.a, gameplay=s.file("Ric Flair vs Arn Anderson.mp4"))
    s.file("Ric Flair vs Arn Anderson 2.mp4")
    for i in (s.a, s.b):
        db.update_clip(i, status="rendered", framing="split")
    assert s.each() == [1]                       # Part 2 already ends on its finish; Part 1 stopped short
    assert s.games() == ["Ric Flair vs Arn Anderson 2.mp4", "Ric Flair vs Arn Anderson.mp4"]
    db.update_clip(s.b, status="rejected")
    with pytest.raises(ValueError, match="other part was removed"):
        s.each(False)


def test_a_new_capture_beside_a_rendered_part_means_a_match_each(cfg, story):
    s = story.split()
    parts.update(s.a, gameplay=s.file("Ric Flair vs Arn Anderson.mp4"))
    db.update_clip(s.a, status="rendered", framing="split")
    parts.update(s.b, gameplay=s.file("Hulk Hogan vs Sting.mp4"))
    assert s.games() == ["Ric Flair vs Arn Anderson.mp4", "Hulk Hogan vs Sting.mp4"]
    assert s.get(s.a)["own_match"] == s.get(s.b)["own_match"] == 1


def test_setting_starts_new_stories_with_a_match_each(cfg, story, monkeypatch):
    cfg["part_matches"] = "each"
    s = story.split()
    assert s.get(s.a)["own_match"] == s.get(s.b)["own_match"] == 1
    s.file("Ric Flair vs Arn Anderson.mp4")
    done = []
    monkeypatch.setattr(pipeline, "render_clip", lambda cfg, cid, log: done.append(cid) or "x.mp4")
    pipeline.auto_pick_and_render(dict(cfg, auto_clips=1, framing_mode="split", no_2k_match="bin"), s.iid, lambda m: None)
    assert done == [s.a] and s.get(s.b)["status"] == "needs_2k"      # Part 2 waits for its own recording


@needs_ffmpeg
def test_part_one_ends_on_its_own_finish(cfg, media, claude, story, monkeypatch):
    cfg.update(proofread_captions=False, find_match_end=False, minute_rule=False)
    s = story.split(end=60)
    db.update_interview(s.iid, source_path=str(media.interview))
    db.update_clip(s.a, start=0, end=5, framing="split", gameplay=str(media.capture))
    db.update_clip(s.b, start=5, end=9, framing="split")
    plans = []
    real = render._gameplay_inputs
    monkeypatch.setattr(render, "_gameplay_inputs", lambda plan, *a: plans.append(plan) or real(plan, *a))
    length = render.util.probe(media.capture)["duration"]
    pipeline.render_clip(cfg, s.a, lambda m: None)
    s.each()
    pipeline.render_clip(cfg, s.a, lambda m: None)
    ends = [p[-1][1] + p[-1][2] for p in plans]
    assert ends[1] == pytest.approx(length, abs=0.1) and ends[0] < length - 4
