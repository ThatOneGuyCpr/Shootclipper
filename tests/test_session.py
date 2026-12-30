"""A recording session: the whole 2K bin, one match after another, against the stand-in OBS."""
import pytest

from clipper import db, obs

from test_obs import FakeObs, bin_, until  # noqa: F401


@pytest.fixture
def session(bin_, monkeypatch):                                      # noqa: F811
    """Two clips share Bret vs Owen; one more needs Flair vs Sting."""
    api, fake, ids, game = bin_
    monkeypatch.setattr(obs, "FALSE_START", 0)
    iid = db.add_interview("Flair shoot")
    c, = db.add_clips(iid, [{"title": "c", "start": 0, "end": 70, "gameplay_wrestlers": ["Ric Flair", "Sting"]}])
    api.bin_add(c)
    said = []
    from clipper import remind
    monkeypatch.setattr(remind, "notify", lambda t, b: said.append((t, b)))

    class S:
        pass
    s = S()
    s.api, s.fake, s.ids, s.c, s.game, s.said = api, fake, ids, c, game, said
    s.now = lambda: api.poll()["data"]["session"]
    s.press = lambda what: api.session_press(what)

    def start():
        assert "error" not in api.session_start(), api.session_start()
    s.start = start

    def match(by="app"):
        """Record one match, from the app or with OBS's own hotkey."""
        if by == "app":
            s.press("record")
        else:
            fake.n += 1
            fake.path, fake.active = str(fake.folder / f"hotkey {fake.n}.mkv"), True
            open(fake.path, "wb").write(b"video")
            fake.event("STARTED", fake.path)
        until(lambda: s.now()["recording"] is not None)
        n = len(s.now()["done"])
        s.press("stop") if by == "app" else fake.finish()
        until(lambda: s.now()["recording"] is None and not s.now()["saving"] and len(s.now()["done"]) == n + 1)
    s.match = match
    yield s
    if api._session.on:
        s.press("end")
        until(lambda: not api._session.on)


@pytest.mark.parametrize("by", ["app", "hotkey"])
def test_the_whole_bin_in_one_go(session, by):
    s = session
    s.start()
    st = s.now()
    assert st["current"]["matchup"] == "Bret Hart vs Owen Hart"      # finishes two clips, so it's first
    assert st["next"]["matchup"] == "Ric Flair vs Sting" and st["left"] == 1
    assert "session is running" in s.api.obs_record([s.c])["error"]
    s.match(by)
    assert s.now()["current"]["matchup"] == "Ric Flair vs Sting"
    assert s.said[-1][1] == "Next: Ric Flair vs Sting, at least 2:20"
    s.match(by)
    st = s.now()
    assert st["current"] is None and [d["matchup"] for d in st["done"]] == ["Bret Hart vs Owen Hart", "Ric Flair vs Sting"]
    assert {db.get_clip(i)["gameplay"] for i in s.ids} == {str(s.game / "Bret Hart vs Owen Hart.mkv")}
    assert db.get_clip(s.c)["gameplay"] == str(s.game / "Ric Flair vs Sting.mkv")
    s.press("end")
    until(lambda: s.now()["over"])
    s.press("close")
    assert s.now() is None
    assert "already has a capture" in s.api.session_start()["error"]


def test_redo_replaces_a_bad_take(session):
    s = session
    s.start()
    s.match()
    bad = s.game / "Bret Hart vs Owen Hart.mkv"
    original = s.fake.folder / "2026-12-23 1.mkv"
    assert bad.exists()
    s.press("redo")
    until(lambda: not s.now()["done"])
    st = s.now()
    assert st["current"]["matchup"] == "Bret Hart vs Owen Hart" and st["next"]["matchup"] == "Ric Flair vs Sting"
    assert st["left"] == 1 and not bad.exists() and original.exists()
    assert db.get_clip(s.ids[0])["gameplay"] == ""
    s.match()
    assert db.get_clip(s.ids[0])["gameplay"] == str(bad) and s.now()["current"]["matchup"] == "Ric Flair vs Sting"
    s.match()
    s.press("redo")                                                  # the last one can be redone too
    until(lambda: (s.now()["current"] or {}).get("matchup") == "Ric Flair vs Sting")


def test_skip_a_slip_and_ending_mid_match(session, monkeypatch):
    s = session
    s.start()
    monkeypatch.setattr(obs, "FALSE_START", 20)
    s.press("record")
    until(lambda: s.now()["recording"] is not None)
    assert s.api.poll()["data"]["recording"]["matchup"] == "Bret Hart vs Owen Hart"
    assert "Stop the recording first" in s.press("skip")["error"]
    s.api.obs_stop()                                                 # the bottom bar's Stop
    until(lambda: s.now()["wrong"])
    assert "wasn't used" in s.now()["note"] and s.now()["current"]["matchup"] == "Bret Hart vs Owen Hart"
    monkeypatch.setattr(obs, "FALSE_START", 0)
    s.press("skip")
    until(lambda: s.now()["current"]["matchup"] == "Ric Flair vs Sting")
    s.press("record")
    until(lambda: s.now()["recording"] is not None)
    s.press("end")                                                   # the match in progress is kept
    until(lambda: s.now()["over"])
    assert db.get_clip(s.c)["gameplay"] and not db.get_clip(s.ids[0])["gameplay"]


def test_one_recording_that_suits_the_next_matchup_too(session):
    s = session
    s.api.bin_matchup([s.c], "Owen Hart")                            # "Owen Hart vs anyone"
    s.start()
    assert s.now()["next"]["matchup"] == "Owen Hart vs anyone"
    s.match()
    until(lambda: s.now()["current"] is None)


def test_losing_obs_ends_it_and_keeps_what_was_saved(session):
    s = session
    s.start()
    s.match()
    for c in s.fake.conns:
        c.shutdown(2)
    until(lambda: s.now()["over"])
    assert "OBS closed the connection" in s.now()["note"] and db.get_clip(s.ids[0])["gameplay"]


def test_obs_that_cant_record_says_so(session):
    s = session
    s.start()
    s.fake.fail_start = True
    s.press("record")
    until(lambda: s.now()["wrong"])
    assert "couldn't record" in s.now()["note"] and s.now()["current"]["matchup"] == "Bret Hart vs Owen Hart"
