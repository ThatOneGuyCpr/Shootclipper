"""The X beside an interview in Review."""
from clipper import db, pipeline, twokbin
from clipper.api import Api


def setup(tmp_path):
    src = tmp_path / "s.mp4"
    src.write_bytes(b"x")
    ids = []
    for name in ("Rowan", "Cornette"):
        i = db.add_interview(name, workdir=str(tmp_path))
        db.update_interview(i, status="analyzed", source_path=str(src))
        db.add_clips(i, [{"title": f"{name} {k}", "start": k * 100, "end": k * 100 + 70, "rating": 4,
                          "gameplay_wrestlers": ["A Man", "B Man"]} for k in range(4)])
        ids.append(i)
    return ids


def test_clears_unfinished_clips_and_keeps_finished_ones(cfg, tmp_path):
    a, b = setup(tmp_path)
    api = Api()
    one, two, three, four = sorted(c["id"] for c in db.list_clips(a))
    out = tmp_path / "o.mp4"
    out.write_bytes(b"video")
    db.update_clip(one, status="scheduled", scheduled_for="Mon", output_path=str(out))
    twokbin.add([two])
    db.update_clip(three, status="approved")
    assert api.clear_review(a)["data"] == 3
    assert {c["id"]: c["status"] for c in db.list_clips(a)} == {
        one: "scheduled", two: "rejected", three: "rejected", four: "rejected"}
    assert out.exists() and not twokbin.clips()
    assert [i["title"] for i in api.review_list()["data"]] == ["Cornette"]
    assert {c["status"] for c in db.list_clips(b)} == {"suggested"}
    assert [c["id"] for c in api.library("scheduled")["data"]["items"]] == [one]
    assert {i["title"] for i in api.get_state()["data"]["interviews"]} == {"Rowan", "Cornette"}
    p = api.poll()["data"]
    assert (p["to_review"], p["to_post"]) == (4, 0)                  # Cornette's four; Rowan is gone
    # Opening it on purpose, from Home or from one of its Library clips, brings it back.
    assert len(api.review_list(a)["data"]) == 2
    api.clear_review(a)
    assert len(api.review_list(None, one)["data"]) == 2 and len(api.review_list()["data"]) == 2


def test_a_clip_removed_mid_job_isnt_rendered(cfg, tmp_path, monkeypatch):
    a, _ = setup(tmp_path)
    api = Api()
    done = []

    def render(cfg, cid, log):
        done.append(cid)
        db.update_clip(cid, status="rendered")
        api.clear_review(a)
        return "x.mp4"
    monkeypatch.setattr(pipeline, "render_clip", render)
    monkeypatch.setattr(pipeline, "choose_layout", lambda *x: "face")
    pipeline.auto_pick_and_render(dict(cfg, auto_clips=3), a, lambda m: None)
    assert len(done) == 1
