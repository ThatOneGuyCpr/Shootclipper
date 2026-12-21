"""The minute rule, the repeat-story guard, graphics card encoding and backups."""
from pathlib import Path

from clipper import analyze, db, pipeline, render


def clip(iid, title, start, end, **kw):
    db.add_clips(iid, [dict({"title": title, "start": start, "end": end, "rating": 5}, **kw)])
    return [c for c in db.list_clips(iid) if c["title"] == title][0]


def test_final_length_counts_card_and_cold_open(cfg):
    c = {"start": 10.0, "end": 60.0, "context_card": "2005. Cornette runs OVW.", "teaser_start": 30.0, "teaser_end": 32.5}
    assert render.final_length(dict(cfg, context_cards=False, cold_open=False), c) == 50.0
    with_both = render.final_length(dict(cfg, context_cards=True, cold_open=True), c)
    assert with_both == 50.0 + render.card_duration(c["context_card"]) + 2.5
    assert render.too_short(dict(cfg, minute_rule=True), dict(c, end=70.0))       # 60s flat isn't over a minute
    assert not render.too_short(dict(cfg, minute_rule=True), dict(c, end=71.5))
    assert not render.too_short(dict(cfg, minute_rule=False), c)


def test_prompt_asks_for_a_minute_only_when_the_rule_is_on():
    assert "at least 62 seconds" in analyze.editorial(True)
    assert "single devastating line" in analyze.editorial(False)
    assert "{SHORT_RULE}" not in analyze.editorial(True)


def test_make_clips_skips_short_clips_and_retellings(cfg, monkeypatch, tmp_path):
    cfg["minute_rule"] = True
    iid = db.add_interview("Flair shoot", workdir=str(tmp_path))
    old = clip(iid, "Spartacus (2019 telling)", 0, 90)
    db.update_clip(old["id"], status="posted")
    short = clip(iid, "One-liner", 100, 130)
    repeat = clip(iid, "Spartacus again", 200, 300, repeat_of=old["id"])
    good = clip(iid, "Arn's advice", 400, 480, rating=4)
    rendered = []
    monkeypatch.setattr(pipeline, "render_clip", lambda cfg, cid, log: rendered.append(cid) or "x.mp4")
    monkeypatch.setattr(pipeline, "choose_layout", lambda *a: "face")
    monkeypatch.setattr(pipeline.transcribe, "load", lambda wd: {})
    log = []
    pipeline.auto_pick_and_render(dict(cfg, auto_clips=3), iid, log.append)
    assert rendered == [good["id"]]
    text = "\n".join(log)
    assert "under a minute" in text and "retells a story" in text
    assert {c["id"]: c["status"] for c in db.list_clips(iid)}[short["id"]] == "suggested"


def test_repeat_of_is_kept_only_for_real_made_clips(cfg, tmp_path):
    iid = db.add_interview("Shoot", workdir=str(tmp_path))
    made = clip(iid, "The original", 0, 90)
    db.update_clip(made["id"], status="rendered")
    words = [{"w": f"word{k}", "s": k * 0.5, "e": k * 0.5 + 0.4} for k in range(400)]
    data = {"duration": 200.0, "segments": [{"start": 0, "end": 200, "text": "", "words": words}]}
    picks = [{"title": "Retold", "start": 10, "end": 80, "repeat_of": made["id"]},
             {"title": "Made-up number", "start": 100, "end": 170, "repeat_of": 99999},
             {"title": "Junk", "start": 20, "end": 90, "repeat_of": "abc"}]
    analyze.ingest_result(db.get_interview(iid), data, {"interview": {}, "clips": picks})
    got = {c["title"]: c["repeat_of"] for c in db.list_clips(iid)}
    assert got["Retold"] == made["id"] and got["Made-up number"] == 0 and got["Junk"] == 0


def test_claude_sees_made_clips_with_numbers(cfg):
    iid = db.add_interview("Shoot")
    c = clip(iid, "Herd wanted Spartacus", 0, 90, speaker="Ric Flair")
    db.update_clip(c["id"], status="posted")
    clip(iid, "Just a suggestion", 100, 190)
    assert db.library_digest() == [f"#{c['id']} Ric Flair: Herd wanted Spartacus (posted)"]


def test_graphics_card_encode_falls_back_to_the_processor(cfg, monkeypatch):
    from clipper import encoder, util
    monkeypatch.setattr(encoder, "_found", "h264_amf")
    monkeypatch.setattr(encoder, "_broken", set())
    tried = []

    def fake_run(cmd, **kw):
        tried.append(cmd[cmd.index("-c:v") + 1])
        if cmd[cmd.index("-c:v") + 1] == "h264_amf":
            raise RuntimeError("ffmpeg failed:\n[h264_amf] AMF failed to initialise")
    monkeypatch.setattr(util, "run", fake_run)
    log = []
    encoder.run(cfg, lambda video: ["ffmpeg", "-i", "x", *video, "out.mp4"], log.append)
    assert tried == ["h264_amf", "libx264"]
    assert "redoing it on the processor" in log[0]
    encoder.run(cfg, lambda video: ["ffmpeg", "-i", "x", *video, "out.mp4"], log.append)
    assert tried[-1] == "libx264"                           # the card isn't retried this session
    assert "failed a render" in encoder.describe(cfg)


def test_processor_only_setting_skips_the_card(cfg, monkeypatch):
    from clipper import encoder, util
    monkeypatch.setattr(encoder, "_found", "h264_nvenc")
    monkeypatch.setattr(encoder, "_broken", set())
    seen = []
    monkeypatch.setattr(util, "run", lambda cmd, **kw: seen.append(cmd[cmd.index("-c:v") + 1]))
    encoder.run(dict(cfg, video_encoder="cpu"), lambda v: ["ffmpeg", *v], kind="preview")
    encoder.run(dict(cfg, video_encoder="auto"), lambda v: ["ffmpeg", *v])
    assert seen == ["libx264", "h264_nvenc"]


def test_backup_and_restore_round_trip(cfg, tmp_path):
    import zipfile
    import pytest
    from clipper import backup, config
    iid = db.add_interview("Cornette shoot")
    c = clip(iid, "Tennis racket", 0, 90, speaker="Jim Cornette")
    db.update_clip(c["id"], status="posted", views=48000)
    (config.APP_DIR / "old_school.txt").write_text("Jim Cornette\nBobby Heenan\n")
    saved = backup.make(tmp_path / "b.zip")
    with zipfile.ZipFile(saved) as z:
        assert {"manifest.json", "library.db", "config.json", "old_school.txt"} <= set(z.namelist())
        assert ".apikey" not in z.namelist()

    # Things change after the backup...
    db.update_clip(c["id"], views=0)
    clip(iid, "Made after the backup", 100, 190)
    (config.APP_DIR / "old_school.txt").write_text("Nobody\n")
    moved = dict(config.load(), gameplay_dir=str(tmp_path / "here"))
    config.save(moved)

    res = backup.restore(saved)
    assert res["clips"] == 1 and db.get_clip(c["id"])["views"] == 48000
    assert "Bobby Heenan" in (config.APP_DIR / "old_school.txt").read_text()
    assert Path(res["safety"]).exists()                         # what was there before is kept
    titles = {x["title"] for x in db.list_clips()}
    assert titles == {"Tennis racket"}
    # Undo: restoring the safety copy brings the later clip back.
    backup.restore(res["safety"])
    assert {x["title"] for x in db.list_clips()} == {"Tennis racket", "Made after the backup"}

    bad = tmp_path / "nope.zip"
    with zipfile.ZipFile(bad, "w") as z:
        z.writestr("hello.txt", "hi")
    with pytest.raises(ValueError, match="isn't a Shoot Clipper backup"):
        backup.restore(bad)


def test_weekly_backup_keeps_the_last_four(cfg, monkeypatch):
    import os
    from clipper import backup
    db.add_interview("x")
    d = backup.folder()
    for k in range(5):
        p = d / f"Weekly 2026-11-0{k + 1} 0900.zip"
        backup.make(p)
        os.utime(p, (1e9 + k, 1e9 + k))                     # long ago
    made = backup.auto()
    assert made and made.exists()
    assert len(list(d.glob("Weekly *.zip"))) == 4
    assert backup.auto() is None                             # not again within the week


# ── 2K matching only uses the clip's own matchup ─────────────────────────────

def _game(tmp_path, *files):
    d = tmp_path / "2K"
    d.mkdir(exist_ok=True)
    for f in files:
        (d / f).write_bytes(b"x")
    return str(d)


def test_a_name_mentioned_in_the_story_doesnt_pull_in_a_capture(cfg, tmp_path, monkeypatch):
    from clipper import config, gameplay
    monkeypatch.setattr(config, "load_names", lambda: ["Erick Rowan", "Randy Orton", "Mick Foley", "Bray Wyatt"])
    folder = _game(tmp_path, "Mick Foley vs Randy Orton.mp4")
    rowan = {"id": 1, "speaker": "Erick Rowan", "gameplay_hint": "Erick Rowan, Bray Wyatt"}
    story = "so Orton comes up to me and Foley is there too"
    assert gameplay.pick(folder, rowan, {}, story) == ""
    # No matchup from Claude: the speaker has to be in it.
    assert gameplay.pick(folder, dict(rowan, gameplay_hint=""), {}, story) == ""
    _game(tmp_path, "Erick Rowan vs Bray Wyatt.mp4", "Erick Rowan vs Braun Strowman.mp4")
    assert gameplay.pick(folder, rowan).endswith("Erick Rowan vs Bray Wyatt.mp4")
    assert gameplay.pick(folder, dict(rowan, gameplay_hint="")) != ""          # Rowan vs anyone


def test_a_shared_last_name_isnt_enough(cfg, tmp_path, monkeypatch):
    from clipper import config, gameplay
    monkeypatch.setattr(config, "load_names", lambda: ["Randy Orton", "Bob Orton", "Roddy Piper", "Mick Foley"])
    folder = _game(tmp_path, "Orton vs Foley.mp4", "Randy Orton vs Mick Foley.mp4")
    bob = {"id": 2, "gameplay_hint": "Bob Orton, Roddy Piper"}
    assert gameplay.pick(folder, bob) == ""
    randy = {"id": 3, "gameplay_hint": "Randy Orton, Mick Foley"}
    assert gameplay.pick(folder, randy).endswith("Randy Orton vs Mick Foley.mp4")
    # Foley's last name is his alone, so "Orton vs Foley" still isn't Randy (Orton is shared).
    assert gameplay.siblings(folder, gameplay.pick(folder, randy), randy) == []


def test_make_clips_sends_an_unmatched_clip_to_the_bin(cfg, tmp_path, monkeypatch):
    from clipper import config
    monkeypatch.setattr(config, "load_names", lambda: ["Erick Rowan", "Randy Orton", "Mick Foley"])
    cfg["gameplay_dir"] = _game(tmp_path, "Mick Foley vs Randy Orton.mp4")
    cfg["framing_mode"] = "split when matched"
    iid = db.add_interview("CVV with Rowan", workdir=str(tmp_path))
    c = clip(iid, "Rowan on the Wyatt Family", 0, 90, speaker="Erick Rowan")
    db.update_clip(c["id"], gameplay_hint="Erick Rowan, Randy Orton")
    data = {"segments": [{"start": 0, "end": 90, "text": "Foley and Orton", "words": []}]}
    assert pipeline.choose_layout(cfg, db.get_clip(c["id"]), db.get_interview(iid), data, print) == "bin"


def test_library_flags_a_finished_clip_with_the_wrong_2k(cfg, tmp_path, monkeypatch):
    from clipper import config
    from clipper.api import Api
    monkeypatch.setattr(config, "load_names", lambda: ["Erick Rowan", "Randy Orton", "Mick Foley", "Bray Wyatt"])
    folder = _game(tmp_path, "Mick Foley vs Randy Orton.mp4")
    api = Api()
    api._cfg["gameplay_dir"] = folder
    iid = db.add_interview("CVV with Rowan")
    wrong = clip(iid, "Rowan story", 0, 90, speaker="Erick Rowan")
    mine = clip(iid, "Picked by hand", 100, 190, speaker="Erick Rowan")
    right = clip(iid, "Foley story", 200, 290, speaker="Mick Foley")
    out = tmp_path / "o.mp4"; out.write_bytes(b"x")
    cap = str(Path(folder) / "Mick Foley vs Randy Orton.mp4")
    for c, hint, pinned in ((wrong, "Erick Rowan, Bray Wyatt", 0), (mine, "Erick Rowan, Bray Wyatt", 1),
                            (right, "Mick Foley, Randy Orton", 0)):
        db.update_clip(c["id"], status="scheduled", output_path=str(out), framing="split", gameplay=cap,
                       gameplay_hint=hint, gameplay_pinned=pinned)
    items = {i["title"]: i["game_off"] for i in api.library("all")["data"]["items"]}
    assert items == {"Rowan story": "Erick Rowan vs Bray Wyatt", "Picked by hand": "", "Foley story": ""}
