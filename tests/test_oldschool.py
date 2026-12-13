"""Old-school interviews in the mix, and interviews whose video is gone."""
from clipper import db, news, pipeline
from clipper.api import Api


def pick(i, era="recent", channel=None, year=""):
    return {"url": f"https://www.youtube.com/watch?v={i:011d}", "title": f"Interview {i}",
            "channel": channel or f"Show {i}", "era": era, "year": year, "why": "w", "topic": "t"}


def ids(picks):
    return [int(p["url"][-11:]) for p in picks]


def test_old_school_and_recent_take_turns():
    picks = [pick(1), pick(2), pick(3), pick(4, "old_school"), pick(5, "old_school"), pick(6)]
    assert ids(news.mix(picks, 0.5)) == [4, 1, 5, 2, 3, 6]
    # A third: one old shoot, then two recent, and so on.
    assert ids(news.mix(picks, 1 / 3)) == [4, 1, 2, 5, 3, 6]
    # Nothing old-school found: the order is left alone.
    assert ids(news.mix([pick(1), pick(2)], 0.5)) == [1, 2]


def test_one_show_cannot_fill_the_list():
    cvv = ["Chris Van Vliet", "Insight with Chris Van Vliet", "Chris Van Vliet Clips"]
    picks = [pick(1, channel=cvv[0]), pick(2, channel=cvv[1]), pick(3, channel=cvv[2]),
             pick(4, "old_school", channel="RF Video"), pick(5)]
    out = ids(news.mix(picks, 0.5))
    assert out[-1] == 3                      # the third CVV pick waits until everything else
    assert news.host("Insight with Chris Van Vliet") == news.host("Chris Van Vliet")
    assert news.host("Something to Wrestle Podcast") == "something to wrestle"


def test_old_school_searches_rotate_through_the_names(cfg, monkeypatch):
    monkeypatch.setattr(news, "_load_list", lambda name: [f"Wrestler {k}" for k in range(12)])
    seen = []
    for _ in range(2):
        qs = news.old_school_queries(cfg, k=4)
        assert len(qs) == 4
        seen += [q for q in qs]
    names = {q.split(" shoot")[0].split(" RF")[0].split(" Kayfabe")[0].split(" YouShoot")[0].split(" full")[0]
             for q in seen}
    assert len(names) == 8                   # no one searched twice in a row


def test_auto_pick_evens_out_the_eras(cfg):
    picks = [pick(1), pick(2, "old_school")]
    assert ids([pipeline.auto_choice(cfg, picks)]) == [2]        # no history: start old-school
    db.add_interview("old one")
    db.update_interview(db.list_interviews()[0]["id"], era="old_school")
    assert ids([pipeline.auto_choice(cfg, picks)]) == [1]        # one old already: now recent
    cfg["old_school_share"] = "most"
    assert ids([pipeline.auto_choice(cfg, picks)]) == [2]
    assert ids([pipeline.auto_choice(cfg, [pick(1)])]) == [1]    # only recent finds: take it


def test_interviews_whose_video_is_gone_leave_your_interviews(cfg, tmp_path):
    api = Api()
    kept, gone, queued = (db.add_interview(t) for t in ("kept", "gone", "queued"))
    video = tmp_path / "kept.mp4"
    video.write_bytes(b"x")
    db.update_interview(kept, status="done", source_path=str(video))
    db.update_interview(gone, status="done", source_path=str(tmp_path / "deleted.mp4"))
    shown = {i["title"] for i in api.get_state()["data"]["interviews"]}
    assert shown == {"kept", "queued"}


def test_deleting_a_library_clip_removes_its_files(cfg, tmp_path):
    import pytest
    api = Api()
    iid = db.add_interview("Shoot")
    db.add_clips(iid, [{"title": "Keep", "start": 0, "end": 30, "rating": 4},
                       {"title": "Bin it", "start": 40, "end": 70, "rating": 3}])
    keep, drop = db.list_clips(iid)
    files = []
    for c in (keep, drop):
        out = tmp_path / f"clip{c['id']}.mp4"
        for f in (out, out.with_suffix(".txt"), out.with_suffix(".cover.jpg")):
            f.write_bytes(b"x")
        files.append(out)
        db.update_clip(c["id"], status="rendered", output_path=str(out))
    db.update_clip(drop["id"], status="scheduled", scheduled_for="Mon 6 PM")

    assert api.delete_clip(drop["id"])["data"] is True
    assert not any(f.exists() for f in (files[1], files[1].with_suffix(".txt"), files[1].with_suffix(".cover.jpg")))
    assert files[0].exists()
    gone = db.get_clip(drop["id"])
    assert (gone["status"], gone["output_path"], gone["scheduled_for"]) == ("rejected", "", "")
    assert [c["title"] for c in api.library("all")["data"]["items"]] == ["Keep"]

    db.update_clip(keep["id"], status="posted")
    assert "posted" in api.delete_clip(keep["id"])["error"]


# ── bug pass, Dec 13 ──────────────────────────────────────────────────────────

def test_rerendering_a_scheduled_clip_keeps_its_slot(cfg, monkeypatch, tmp_path):
    from clipper import render
    iid = db.add_interview("Shoot", workdir=str(tmp_path))
    src = tmp_path / "s.mp4"; src.write_bytes(b"x")
    db.update_interview(iid, status="done", source_path=str(src))
    db.add_clips(iid, [{"title": "Story", "start": 0, "end": 30}])
    cid = db.list_clips(iid)[0]["id"]
    old = tmp_path / "old_name.mp4"
    for f in (old, old.with_suffix(".txt"), old.with_suffix(".cover.jpg")):
        f.write_bytes(b"old")
    db.update_clip(cid, status="scheduled", scheduled_for="Mon Dec 14 07:30 PM", output_path=str(old))
    new = tmp_path / "new_name.mp4"
    monkeypatch.setattr(render, "render_clip", lambda *a, **k: (new.write_bytes(b"new"), new)[1])
    monkeypatch.setattr(pipeline.proof, "ensure", lambda cfg, iv, clip, data, log: data)
    pipeline.render_clip(cfg, cid, lambda m: None)
    c = db.get_clip(cid)
    assert (c["status"], c["scheduled_for"], c["output_path"]) == ("scheduled", "Mon Dec 14 07:30 PM", str(new))
    assert not old.exists() and not old.with_suffix(".txt").exists()
    assert new.with_suffix(".cover.jpg").read_bytes() == b"old"       # the chosen cover comes along
    assert c["cover"] == str(new.with_suffix(".cover.jpg"))


def test_render_button_leaves_finished_clips_where_they_are(cfg):
    api = Api()
    iid = db.add_interview("Shoot")
    db.add_clips(iid, [{"title": "Story", "start": 0, "end": 30}])
    cid = db.list_clips(iid)[0]["id"]
    db.update_clip(cid, status="scheduled")
    api._busy, api._label = True, "Making clips"
    assert "still running" in api.render_clip(cid)["error"]
    assert db.get_clip(cid)["status"] == "scheduled"


def test_schedule_refuses_when_there_are_no_posting_days(cfg):
    api = Api()
    api._cfg["post_days"] = []
    iid = db.add_interview("Shoot")
    db.add_clips(iid, [{"title": "Story", "start": 0, "end": 30}])
    cid = db.list_clips(iid)[0]["id"]
    db.update_clip(cid, status="rendered")
    assert "posting days" in api.schedule(cid)["error"]
    assert db.get_clip(cid)["status"] == "rendered"


def test_bin_waits_for_the_matchup_it_asked_for(cfg, tmp_path):
    from clipper import twokbin
    game = tmp_path / "2K"; game.mkdir()
    cfg["gameplay_dir"] = str(game)
    iid = db.add_interview("Cornette shoot")
    db.add_clips(iid, [{"title": "Story", "start": 0, "end": 30, "speaker": "Jim Cornette",
                        "gameplay_wrestlers": ["Bret Hart", "Shawn Michaels"]}])
    cid = db.list_clips(iid)[0]["id"]
    twokbin.add([cid])
    (game / "Jim Cornette vs Bobby Eaton.mp4").write_bytes(b"x")    # the speaker, wrong match
    (game / "Bret Hart vs Owen Hart.mp4").write_bytes(b"x")         # only one of the two
    assert twokbin.ready(cfg) == []
    (game / "Shawn Michaels vs Bret Hart.mp4").write_bytes(b"x")
    assert twokbin.ready(cfg) == [cid]
    assert db.get_clip(cid)["gameplay"].endswith("Shawn Michaels vs Bret Hart.mp4")
