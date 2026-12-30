"""Things that went wrong quietly: a posting day filled twice, names bleeped as swears, the same
video queued twice, and a video that no longer matches what Review says."""
import datetime as dt
import json
from pathlib import Path

import pytest

from clipper import db, finalcheck, ingest, pipeline, posting, render

MONDAY = dt.datetime(2026, 12, 28, 9)


def clips(cfg, n, **kw):
    iid = db.add_interview("iv", url="https://youtu.be/AbCdEfGhIjk?si=share", workdir=cfg["workspace"])
    ids = db.add_clips(iid, [{"title": f"c{i}", "start": 0, "end": 70, "speaker": f"S{i}"} for i in range(n)])
    for i in ids:
        db.update_clip(i, **dict({"status": "rendered", "output_path": "x.mp4"}, **kw))
    return ids


def test_changing_the_posting_time_doesnt_reopen_full_days(cfg):
    cfg.update(post_days=[0, 2, 4], post_time="19:30")
    a, b = clips(cfg, 2)
    posting.schedule(cfg, a, MONDAY)
    posting.schedule(cfg, b, MONDAY)
    cfg["post_time"] = "18:00"
    assert [s.date().isoformat() for s in posting.open_slots(cfg, MONDAY)] == ["2027-01-01"]


def test_a_day_that_already_had_its_post_is_full(cfg):
    cfg.update(post_days=[0], post_time="19:30")
    clips(cfg, 1, status="posted", posted_at="2026-12-28T08:00")
    assert posting.open_slots(cfg, MONDAY) == []


@pytest.mark.parametrize("word,after", [("Hancock", ""), ("Yoshitatsu", ""), ("cocky", ""), ("peacock", ""),
                                        ("Dickinson", ""), ("cocktail", ""), ("Dick", "Murdoch"), ("Dick", "Slater")])
def test_names_and_innocent_words_are_not_bleeped(word, after):
    assert render._mask(word, after) == word


@pytest.mark.parametrize("word", ["fuck", "fucking", "Motherfucker", "bullshit,", "shitty", "bitches", "dick", "dicks.",
                                  "cocksucker", "pussy", "whore", "dickhead", "shit's"])
def test_swears_still_are(word):
    assert "*" in render._mask(word) and render._mask(word, "head") != word


def test_dick_at_the_end_of_a_sentence_is_the_swear():
    assert render._mask("Dick,", "Vince") == "D**k,"


@pytest.mark.parametrize("url", ["https://youtu.be/AbCdEfGhIjk", "https://www.youtube.com/watch?v=AbCdEfGhIjk&t=90s",
                                 "https://m.youtube.com/watch?app=desktop&v=AbCdEfGhIjk", "https://youtube.com/shorts/AbCdEfGhIjk",
                                 "https://www.youtube.com/live/AbCdEfGhIjk?si=x"])
def test_one_video_is_one_video_however_its_linked(cfg, url):
    clips(cfg, 1)
    assert ingest.already_added(url)["title"] == "iv"
    assert not ingest.already_added("https://youtu.be/zzzzzzzzzzz")


def test_found_interviews_leaves_out_one_you_added_by_share_link(cfg):
    clips(cfg, 1)
    picks = [{"url": f"https://www.youtube.com/watch?v={v}", "title": "t", "channel": "c"} for v in ("AbCdEfGhIjk", "zzzzzzzzzzz")]
    (Path(cfg["workspace"]) / "picks.json").write_text(json.dumps(picks))
    assert [p["url"][-11:] for p in pipeline.fresh_picks(cfg)] == ["zzzzzzzzzzz"]


def test_a_clip_changed_after_rendering_is_flagged(cfg):
    cid = clips(cfg, 1)[0]
    assert pipeline.changed_since_render(cfg, db.get_clip(cid)) == []           # rendered before this was kept
    db.update_clip(cid, made_with=json.dumps(pipeline.recipe(cfg, db.get_clip(cid))))
    assert pipeline.changed_since_render(cfg, db.get_clip(cid)) == []
    db.update_clip(cid, caption="new caption")                                   # not in the video
    assert pipeline.changed_since_render(cfg, db.get_clip(cid)) == []
    db.update_clip(cid, end=64, speaker="Jim Cornette")
    c = db.get_clip(cid)
    assert pipeline.changed_since_render(cfg, c) == ["length", "speaker"]
    assert any(level == "bad" and "Render it again" in text for level, text in finalcheck._post(cfg, c))


def test_fresh_views_dont_count_as_flops():
    iid = db.add_interview("x")
    ids = db.add_clips(iid, [{"title": t, "start": 0, "end": 70} for t in ("old", "new")])
    ago = lambda d: (dt.datetime.now() - dt.timedelta(days=d)).isoformat(timespec="minutes")
    db.update_clip(ids[0], status="posted", views=500, posted_at=ago(9))
    db.update_clip(ids[1], status="posted", views=12, posted_at=ago(1))
    assert [r["title"] for r in db.performance()] == ["old"]
