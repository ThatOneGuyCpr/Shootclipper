"""The week ahead: what fills each posting slot and what's in the way."""
import datetime as dt

from clipper import db, planner, posting
from clipper.api import Api

from test_posting import SUNDAY, clips


def states(cfg, now=SUNDAY):
    w = planner.week(cfg, now)
    return w, [(at.strftime("%a"), state, c and c["title"]) for at, state, c, _ in w["slots"]]


def test_nearest_to_done_fills_first(cfg, tmp_path):
    video = tmp_path / "v.mp4"
    video.write_bytes(b"x")
    cfg["post_days"] = [0, 1, 2, 3, 4]
    flair, = clips("Flair")                                         # rendered
    iid = db.add_interview("Shoot", source_path=str(video))
    db.update_interview(iid, status="analyzed")
    new = db.add_clips(iid, [
        {"title": "suggested", "start": 0, "end": 70, "rating": 5, "speaker": "Piper"},
        {"title": "weak", "start": 0, "end": 70, "rating": 2, "speaker": "Savage"},
        {"title": "needs match", "start": 0, "end": 70, "rating": 4, "gameplay_wrestlers": ["Bret Hart", "Owen Hart"]},
        {"title": "approved", "start": 0, "end": 70, "rating": 3}])
    db.update_clip(new[2], status="needs_2k")
    db.update_clip(new[3], status="approved")
    w, got = states(cfg)
    assert got == [("Mon", "finished", "Flair 0"), ("Tue", "render", "approved"), ("Wed", "record", "needs match"),
                   ("Thu", "review", "suggested"), ("Fri", "empty", None)]
    assert (w["ready"], w["total"]) == (1, 5)
    assert w["todo"] == {"late": 0, "upload": 0, "fill": 1, "render": [new[3]], "record": ["Bret Hart vs Owen Hart"],
                         "review": 1, "empty": 1}
    assert all(not c["scheduled_at"] for c in db.list_clips())      # a plan, not a booking
    db.update_interview(iid, review_hidden=1)                       # cleared from Review
    assert "suggested" not in str(states(cfg)[1])
    assert flair


def test_the_plan_matches_what_fill_does(cfg):
    clips("Flair", "Flair", "Heenan", "Piper")
    plan = [(d, t) for d, _, t in states(cfg)[1]]
    posting.fill(cfg, SUNDAY)
    w, after = states(cfg)
    assert plan == [(d, t) for d, _, t in after] and w["ready"] == 3
    assert {s for _, s, _ in after} == {"ready"}
    db.update_clip(posting.queue()[0]["id"], uploaded_at="x")
    assert states(cfg)[1][0][1] == "uploaded"


def test_parts_stay_in_order_and_missed_times_show(cfg):
    a, b = (c["id"] for c in clips("Flair", "Flair"))
    db.update_clip(a, part=1, part_group=a, status="approved")      # Part 2 is rendered, Part 1 isn't
    db.update_clip(b, part=2, part_group=a)
    assert [s for _, s, _ in states(cfg)[1]] == ["render", "finished", "empty"]
    posting.give_slot(a, SUNDAY - dt.timedelta(days=1))
    w, got = states(cfg)
    assert got[0][1] == "late" and w["todo"]["late"] == 1 and w["total"] == 3


def test_week_for_the_page(cfg):
    clips("Flair")
    d = Api().week()["data"]
    row = next(s for s in d["slots"] if s["clip"])
    assert row["clip"]["title"] == "Flair 0" and row["state"] == "finished" and row["time"] == "7:30 PM"
    assert "Nothing this week" in Api().week_render()["error"]


def test_week_render_does_bin_and_approved_clips(cfg, monkeypatch, tmp_path):
    from clipper import pipeline
    import time
    game = tmp_path / "2K"
    game.mkdir()
    (game / "Bret Hart vs Owen Hart.mp4").write_bytes(b"x")
    api = Api()
    api._cfg.update(cfg, gameplay_dir=str(game))
    iid = db.add_interview("Shoot")
    a, b = db.add_clips(iid, [{"title": "bin", "start": 0, "end": 70, "gameplay_wrestlers": ["Bret Hart", "Owen Hart"]},
                              {"title": "ok", "start": 0, "end": 70}])
    db.update_clip(a, status="needs_2k")
    db.update_clip(b, status="approved", framing="wide")
    seen = {}

    def render(cfg, cid, log):
        seen[cid] = (db.get_clip(cid)["framing"], bool(db.get_clip(cid)["gameplay"]))
        if cid == b:
            raise RuntimeError("no disk space")
    monkeypatch.setattr(pipeline, "render_clip", render)
    assert "error" not in api.week_render()
    while api.poll()["data"]["busy"]:
        time.sleep(0.05)
    assert seen == {a: ("split", True), b: ("wide", False)}
    assert db.get_clip(b)["status"] == "approved"                   # a failed one stays where it was
