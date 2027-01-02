"""OBS saving straight into the 2K folder, under its own date names."""
from pathlib import Path

import pytest

from clipper import applog, db, finalcheck, gameplay, twokbin
from clipper.api import Api

from test_obs import bin_, until  # noqa: F401
from test_session import session  # noqa: F401


@pytest.fixture(autouse=True)
def quick(monkeypatch):
    monkeypatch.setattr(twokbin, "REMUX_WAIT", 0)


def says_wrong(api, cid):
    c = db.get_clip(cid)
    return bool(api._game_off(c)) or any("doesn't match" in t for _, t in finalcheck._post(api._cfg, c))


def record(api, fake, ids):
    n = len(api._log_lines)
    assert "error" not in api.obs_record([ids[0]])
    api.obs_stop()
    until(lambda: any("attached" in x for x in api._log_lines[n:]))


def test_the_file_gets_the_matchups_name(bin_):                       # noqa: F811
    api, fake, ids, game = bin_
    fake.folder = game
    record(api, fake, ids)
    want = game / "Bret Hart vs Owen Hart.mkv"
    assert [p.name for p in game.iterdir()] == [want.name]
    assert {db.get_clip(i)["gameplay"] for i in ids} == {str(want)}
    assert not says_wrong(api, ids[0])
    new, = db.add_clips(db.get_clip(ids[0])["interview_id"], [
        {"title": "later", "start": 0, "end": 70, "gameplay_wrestlers": ["Owen Hart", "Bret Hart"]}])
    assert gameplay.pick(str(game), db.get_clip(new)) == str(want)     # found by name for later clips
    record(api, fake, ids)                                            # a second one doesn't replace the first
    assert sorted(p.name for p in game.iterdir()) == ["Bret Hart vs Owen Hart 2.mkv", want.name]


def test_named_even_if_the_clips_left_the_bin(bin_):                  # noqa: F811
    api, fake, ids, game = bin_
    fake.folder = game
    api.obs_record([ids[0]])
    api.bin_remove(ids)
    api.obs_stop()
    until(lambda: "left the 2K bin" in "\n".join(api._log_lines))
    assert (game / "Bret Hart vs Owen Hart.mkv").exists() and not db.get_clip(ids[0])["gameplay"]


def test_obs_making_its_own_mp4(bin_):                                # noqa: F811
    api, fake, ids, game = bin_
    (game / "2026.mkv").write_bytes(b"a")
    (game / "2026.mp4").write_bytes(b"b")
    used = twokbin.name_recording(api._cfg, "Bret Hart vs Owen Hart", str(game / "2026.mkv"))
    assert Path(used).name == "Bret Hart vs Owen Hart.mp4" and (game / "2026.mkv").exists()


def test_a_locked_file_still_counts(bin_, monkeypatch):               # noqa: F811
    api, fake, ids, game = bin_
    fake.folder = game
    monkeypatch.setattr(twokbin, "_rename", lambda *a: None)
    record(api, fake, ids)
    assert Path(db.get_clip(ids[0])["gameplay"]).name == "2026-12-23 1.mkv" and not says_wrong(api, ids[0])
    assert "keeps that name" in "\n".join(api._log_lines)
    api.bin_remove(ids)
    assert not db.get_clip(ids[0])["gameplay_pinned"]


def test_redo_puts_the_old_name_back(session):                       # noqa: F811
    s = session
    s.fake.folder = s.game
    s.start()
    s.match()
    good = s.game / "Bret Hart vs Owen Hart.mkv"
    assert db.get_clip(s.ids[0])["gameplay"] == str(good)
    s.press("redo")
    until(lambda: not s.now()["done"])
    assert [p.name for p in s.game.iterdir()] == ["2026-12-23 1.mkv"] and not db.get_clip(s.ids[0])["gameplay_pinned"]
    s.match()
    assert db.get_clip(s.ids[0])["gameplay"] == str(good)


def test_earlier_recordings_are_cleared_once(bin_):                   # noqa: F811
    api, fake, ids, game = bin_
    for n in ("2026-12-28 21-04-10.mkv", "Foley vs Orton.mkv"):
        (game / n).write_bytes(b"x")
    db.update_clip(ids[0], status="rendered", gameplay=str(game / "2026-12-28 21-04-10.mkv"), gameplay_pinned=0)
    db.update_clip(ids[1], status="rendered", gameplay=str(game / "Foley vs Orton.mkv"), gameplay_pinned=0)
    applog.write("✓ Recorded Bret Hart vs Owen Hart (4:10) and attached 2026-12-28 21-04-10.mkv")
    assert says_wrong(api, ids[0]) and says_wrong(api, ids[1])
    from clipper import config
    config.save({k: v for k, v in api._cfg.items() if k != "recordings_trusted"})
    again = Api()
    assert not says_wrong(again, ids[0]) and says_wrong(again, ids[1])   # a real mismatch still shows
    assert config.load()["recordings_trusted"]


def test_the_wrong_recording_is_still_caught(bin_):                   # noqa: F811
    """Recorded on the wrong card, one clip already rendered: renaming it flags that clip."""
    api, fake, ids, game = bin_
    fake.folder = game
    record(api, fake, ids)
    db.update_clip(ids[0], status="rendered")
    assert "error" not in api.bin_unmatch([ids[1]], [], "Shawn Michaels vs Ric Flair")
    assert says_wrong(api, ids[0])
