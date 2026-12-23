"""Two-part stories, the quick preview and opening text."""
import datetime as dt
from pathlib import Path

import pytest

from clipper import analyze, db, parts, pipeline, posting, render, transcribe, twokbin, util
from clipper.api import Api

from conftest import needs_ffmpeg


def talk(seconds, stops=()):
    """A transcript of evenly spaced words, with a full stop and a pause at each of `stops`."""
    words, t = [], 0.0
    while t < seconds:
        end = next((s for s in stops if t <= s < t + 0.5), None)
        words.append({"w": "word" + ("." if end is not None else ""), "s": t, "e": t + 0.4})
        t += 1.3 if end is not None else 0.5
    return {"duration": seconds, "segments": [{"start": 0, "end": seconds, "text": "", "words": words}]}


def one(cfg, tmp_path, data, **kw):
    iid = db.add_interview("Shoot", workdir=str(tmp_path))
    transcribe.save(tmp_path, data, "t")
    row = dict({"title": "The plane ride", "speaker": "Ric Flair", "start": 0, "end": 200, "rating": 5,
                "caption": "He opened the door", "gameplay_wrestlers": ["Ric Flair", "Arn Anderson"]}, **kw)
    return iid, db.get_clip(db.add_clips(iid, [row])[0])


def test_split_lands_on_a_sentence_and_keeps_both_over_a_minute(cfg, tmp_path):
    cfg["minute_rule"] = True
    data = talk(200, stops=(30, 92, 110))
    _, c = one(cfg, tmp_path, data)
    a, b = map(db.get_clip, parts.split(cfg, c, data))
    assert 92 <= a["end"] < 94 and a["end"] <= b["start"] < 94.5 and b["end"] == 200
    assert (a["title"], b["title"]) == ("The plane ride (Part 1)", "The plane ride (Part 2)")
    assert (a["caption"], b["caption"]) == ("Part 1: He opened the door", "Part 2: He opened the door")
    assert twokbin.names(b) == twokbin.names(a) == ["Ric Flair", "Arn Anderson"]
    assert parts.partner(a)["id"] == b["id"] and parts.seconds_after(b) == 0
    with pytest.raises(ValueError, match="already one of two parts"):
        parts.split(cfg, a, data)
    _, short = one(cfg, tmp_path, data, end=100)
    with pytest.raises(ValueError, match="about 2:05"):
        parts.split(cfg, short, data)


def test_claude_can_ask_for_two_parts(cfg, tmp_path):
    cfg["minute_rule"] = True
    data = talk(220, stops=(105,))
    iid = db.add_interview("Shoot", workdir=str(tmp_path))
    picks = [{"title": "Long", "start": 0, "end": 210, "split_at": 104, "rating": 5},
             {"title": "Normal", "start": 0, "end": 90, "split_at": 45, "rating": 4}]
    analyze.ingest_result(db.get_interview(iid), data, {"interview": {}, "clips": picks}, cfg)
    assert sorted(c["title"] for c in db.list_clips(iid)) == ["Long (Part 1)", "Long (Part 2)", "Normal"]


def test_make_clips_renders_both_parts_and_the_bin_counts_both(cfg, tmp_path, monkeypatch):
    data = talk(200, stops=(100,))
    iid, c = one(cfg, tmp_path, data)
    ids = parts.split(cfg, c, data)
    done = []
    monkeypatch.setattr(pipeline, "render_clip", lambda cfg, cid, log: done.append(cid) or "x.mp4")
    monkeypatch.setattr(pipeline, "choose_layout", lambda *a: "face")
    pipeline.auto_pick_and_render(dict(cfg, auto_clips=1), iid, lambda m: None)
    assert tuple(done) == ids
    twokbin.add(ids)
    assert twokbin.groups(cfg)[0]["need_seconds"] == pytest.approx(400, abs=4)       # both halves at 2x


def test_part_two_is_scheduled_right_after_part_one(cfg, tmp_path):
    data = talk(200, stops=(100,))
    iid, c = one(cfg, tmp_path, data, rating=4)
    one_, two = parts.split(cfg, c, data)
    other = db.add_clips(iid, [{"title": "Better", "speaker": "Heenan", "start": 0, "end": 70, "rating": 5}])[0]
    for i in (one_, two, other):
        db.update_clip(i, status="rendered")
    sunday = dt.datetime(2026, 12, 27, 14, 0)
    assert posting.fill(cfg, sunday) == 3
    assert [q["id"] for q in posting.queue()] == [other, one_, two]
    # Part 2 alone waits until Part 1 has a time.
    for i in (one_, two):
        db.update_clip(i, status="rendered", scheduled_for="", scheduled_at="")
    db.update_clip(one_, status="needs_2k")
    assert posting.fill(cfg, sunday) == 0


def test_opening_text(cfg, claude, tmp_path):
    claude.answers = {"hooks": {"hooks": ['"Who  was flying the plane?"', "", "Flair at 30,000 feet", "a", "b"]}}
    _, c = one(cfg, tmp_path, talk(60), end=50)
    api = Api()
    assert api.hook_options(c["id"])["data"] == ["Who was flying the plane?", "Flair at 30,000 feet", "a"]
    assert not render.shows_hook(cfg, c)
    api.update_clip(c["id"], {"show_hook": 1})
    assert render.shows_hook(cfg, db.get_clip(c["id"]))
    api.update_clip(c["id"], {"show_hook": -1})
    assert not render.shows_hook(dict(cfg, hook_text=True), db.get_clip(c["id"]))


@needs_ffmpeg
def test_preview_and_part_labels(cfg, media, claude, tmp_path, monkeypatch):
    cfg.update(proofread_captions=False, find_match_end=False)
    data = talk(40, stops=(20,))
    iid, c = one(cfg, tmp_path, data, end=40)
    db.update_interview(iid, source_path=str(media.interview))
    first, second = parts.split(cfg, c, data)
    db.update_clip(first, framing="split", gameplay=str(media.capture))
    subs, plans = [], []
    real_subs, real_inputs = render.build_subs, render._gameplay_inputs
    monkeypatch.setattr(render, "build_subs", lambda *a: real_subs(*a) or subs.append(Path(a[3]).read_text()))
    monkeypatch.setattr(render, "_gameplay_inputs", lambda plan, *a: plans.append(plan) or real_inputs(plan, *a))
    before = db.get_clip(first)
    out = pipeline.preview_clip(cfg, first, lambda m: None)
    assert util.probe(out)["duration"] == pytest.approx(10, abs=0.3)
    assert db.get_clip(first) == before                               # nothing about the clip changed
    assert "PART 1" in subs[0] and "PART 2 NEXT" not in subs[0]
    assert sum(p[2] for p in plans[0]) == pytest.approx(20, abs=0.1)  # 10 s at 2x
    api = Api()
    api._cfg.update(cfg)
    assert api.clip_detail(first)["data"]["preview_url"]
    done = pipeline.render_clip(cfg, first, lambda m: None)
    assert "PART 2 NEXT" in subs[1] and plans[1][0][1] == plans[0][0][1]     # same 2K opening as the preview
    assert util.probe(done)["duration"] == pytest.approx(before["end"], abs=0.3)
    import os
    os.utime(out, (1e9, 1e9))
    assert api.clip_detail(first)["data"]["preview_url"] == ""        # the finished video takes over


def test_part_one_leaves_the_finish_to_part_two():
    assert render.cut_plan([("a", 0, 15, False), ("b", 5, 30, False)], 20) == [("a", 0, 15, False), ("b", 5, 5, False)]


def test_a_part_on_its_own_loses_the_label(cfg, tmp_path, monkeypatch):
    data = talk(200, stops=(100,))
    iid, c = one(cfg, tmp_path, data)
    first, second = parts.split(cfg, c, data)
    seen = []
    monkeypatch.setattr(pipeline, "ensure_source", lambda iv, log: iv)
    monkeypatch.setattr(pipeline.transcribe, "cover", lambda *a: a[4])
    monkeypatch.setattr(pipeline.proof, "ensure", lambda cfg, iv, clip, data, log: data)
    monkeypatch.setattr(render, "render_clip", lambda cfg, iv, clip, *a: seen.append(clip["part"]) or tmp_path / "x.mp4")
    pipeline.render_clip(cfg, first, lambda m: None)
    db.update_clip(second, status="rejected")
    pipeline.render_clip(cfg, first, lambda m: None)
    assert seen == [1, 0]
