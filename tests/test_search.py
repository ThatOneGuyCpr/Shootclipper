"""Search: names as people say and type them, your library, YouTube, and clips about one thing."""
import time

import pytest

from clipper import db, ingest, news, pipeline, screen, search, transcribe
from clipper.api import Api


def count(term, *lines, title=""):
    return search.moments(search.Term(term), list(enumerate(lines)), title)[0]


@pytest.mark.parametrize("term, line, n", [
    ("CM Punk", "So C.M. Punk walks in, and CM Punk's bag is gone", 2),
    ("cm punk", "then c m punk said no", 1),
    ("CM Punk", "#CMPunk #WWE", 1),
    ("CM Punk", "CM Punk was there. But Punk left. I told Punk no.", 3),       # surname, once he's been named
    ("CM Punk", "that punk kid stole my bag", 0),                              # never named
    ("Bret Hart", "Bret Hart was mad. I saw Owen Hart laugh. Then Hart left.", 2),
    ("AJ Styles", "A.J. Styles and a j styles and AJ Styles", 3),
    ("The Undertaker", "Undertaker sat down next to the Undertaker", 2),
    ("The Rock", "we hit a rock and The Rock laughed", 1),
    ("Montreal", "the Montreal screwjob", 1),
    ("Punk", "punks are not Punk", 1),
])
def test_ways_a_name_comes_up(term, line, n):
    assert count(term, line) == n


def test_names_split_across_caption_lines_and_known_from_the_title():
    assert count("CM Punk", "so then CM", "Punk shows up") == 1
    assert count("CM Punk", "so Punk shows up") == 0
    assert count("CM Punk", "so Punk shows up", title="The CM Punk shoot interview") == 1


def test_moments_are_grouped_and_busiest_first():
    n, spots = search.moments(search.Term("Goldberg"), [(5, "Goldberg hit the door"), (400, "Goldberg again"),
                                                        (420, "so Goldberg and Goldberg")])
    assert n == 4 and [(m["t"], m["count"]) for m in spots] == [(400, 3), (5, 1)]
    assert "hit the door" in spots[1]["text"]


def interview(cfg, tmp_path, title, lines, **kw):
    """An analyzed interview with a video file and a transcript of (seconds, text)."""
    iid = db.add_interview(title, url=kw.pop("url", ""))
    wd = tmp_path / f"iv{iid}"
    wd.mkdir()
    (wd / "source.mp4").write_bytes(b"x")
    segs = []
    for t, text in lines:
        ws = [{"w": w, "s": t + k * 0.3, "e": t + k * 0.3 + 0.25} for k, w in enumerate(text.split())]
        segs.append({"start": t, "end": ws[-1]["e"], "text": text, "words": ws})
    transcribe.save(wd, {"duration": 3600.0, "segments": segs}, title)
    db.update_interview(iid, workdir=str(wd), source_path=str(wd / "source.mp4"), status="analyzed", **kw)
    return iid


def test_library_finds_clips_and_what_isnt_a_clip_yet(cfg, tmp_path):
    iid = interview(cfg, tmp_path, "Kevin Owens shoot", [
        (10, "CM Punk told me to lose the singlet"), (600, "years later Punk called me at home"), (900, "anyway the food was bad")])
    a, b, c, d = db.add_clips(iid, [
        {"title": "The singlet", "start": 8, "end": 70, "speaker": "Kevin Owens", "rating": 3},
        {"title": "Bad food", "start": 895, "end": 960, "speaker": "Kevin Owens"},
        {"title": "Punk fight", "caption": "CM Punk squares up", "start": 2000, "end": 2070, "speaker": "Kevin Owens"},
        {"title": "CM Punk, no thanks", "start": 3000, "end": 3070}])
    db.update_clip(d, status="rejected")
    other = interview(cfg, tmp_path, "CM Punk, 2004", [])
    db.update_interview(other, status="queued", workdir="")
    got = Api().search_library("cm punk")["data"]
    assert [x["id"] for x in got["clips"]] == [c, a] and got["clips"][1]["said"] == 1
    mine = {i["id"]: i for i in got["interviews"]}
    assert mine[iid]["spots"] == 1 and mine[iid]["moments"][0]["t"] == 600 and mine[iid]["transcribed"]
    assert mine[other]["spots"] == 0 and not mine[other]["transcribed"]
    assert {x["id"] for x in Api().search_library("Kevin Owens")["data"]["clips"]} == {a, b, c}
    assert not Api().search_library("Sting")["data"]["clips"]
    assert "Type a name" in Api().search_library("  ")["error"]
    (tmp_path / f"iv{iid}" / "source.mp4").unlink()               # video cleaned up: Review hides these
    assert not Api().search_library("cm punk")["data"]["clips"]
    db.update_clip(c, status="posted")
    assert [x["id"] for x in Api().search_library("cm punk")["data"]["clips"]] == [c]


def result(vid, title, channel="Someone", duration=4000):
    return {"url": f"https://www.youtube.com/watch?v={vid:0>11}", "title": title, "channel": channel,
            "duration": duration, "views": 5}


def test_youtube_results_are_interviews_you_dont_have(cfg, monkeypatch):
    asked = []

    def fake(query, n):
        asked.append(query)
        return [result("1", "Colt Cabana tells stories"), result("2", "CM Punk shoot interview 2005"),
                result("3", "CM Punk vs Cena FULL MATCH"), result("4", "CM Punk on WWE", channel="WWE"),
                result("5", "CM Punk clip", duration=60), result("9", "CM Punk tells all", channel="Games With Names and WWE"),
                result("10", "CM Punk shoot interview preview"), result("6", "CM Punk already here")]
    monkeypatch.setattr(news, "youtube_search", fake)
    ingest.add_url(cfg, "https://youtu.be/00000000006", "None / unknown")
    got = Api().search_youtube("CM Punk")["data"]
    assert [v["title"] for v in got] == ["CM Punk shoot interview 2005", "Colt Cabana tells stories"]
    assert len(asked) == 3 and all("CM Punk" in q for q in asked) and "ytimg.com/vi/00000000002" in got[0]["thumb"]

    def down(q, n):
        raise RuntimeError("no internet")
    monkeypatch.setattr(news, "youtube_search", down)
    assert "no internet" in Api().search_youtube("CM Punk")["error"]


def test_caption_counts(cfg, monkeypatch):
    monkeypatch.setattr(screen, "fetch_captions", lambda url, cfg=None: ({"title": "x"}, [(5, "so cm"), (6, "punk walks in")]))
    got = Api().search_mentions("u", "CM Punk")["data"]
    assert got["available"] and got["count"] == 1 and got["moments"][0]["t"] == 5

    def blocked(url, cfg=None):
        raise RuntimeError("Sign in")
    monkeypatch.setattr(screen, "fetch_captions", blocked)
    got = Api().search_mentions("u", "CM Punk")["data"]
    assert not got["available"] and not got["blocked"]

    def signin(url, cfg=None):
        raise RuntimeError("Sign in to confirm you're not a bot")
    monkeypatch.setattr(screen, "fetch_captions", signin)
    assert Api().search_mentions("u", "CM Punk")["data"]["blocked"]


def test_making_clips_carries_the_search_all_the_way(cfg, claude, monkeypatch, tmp_path):
    """The term reaches both the caption read and the clip picker."""
    api = Api()
    went = []
    monkeypatch.setattr(api, "_go", lambda label, iid=None, ask=False: went.append(iid) or True)
    url = result("7", "")["url"]
    assert api.search_make(url, "Cabana shoot", "  CM   Punk ", 4000)["data"] and len(went) == 1
    iv = db.get_interview(went[0])
    assert (iv["focus"], iv["topic"], iv["title"]) == ("CM Punk", "CM Punk", "Cabana shoot")
    assert "already in Your interviews" in api.search_make(url, "x", "CM Punk")["error"]
    assert "Not a YouTube link" in api.search_make("https://evil.example", "x", "CM Punk")["error"]

    monkeypatch.setattr(screen, "fetch_captions", lambda url, cfg=None: ({"title": "Cabana shoot", "duration": 4000.0, "channel": ""},
                                                                        [(k * 5, "words") for k in range(30)]))
    claude.answers = {"stories": {"summary": "s", "stories": [{"start": 100, "end": 200, "title": "Punk", "strength": 5}]}}
    cfg.update(analysis_mode="api", transcribe_mode="stories")
    assert pipeline.story_sections(cfg, iv, tmp_path, lambda m: None)
    assert "ONLY LIST STORIES ABOUT: CM Punk" in str(claude.requests[-1]["messages"])
    from clipper import analyze
    text = analyze.build_context(iv, {"duration": 10, "segments": []}, {})
    assert "ONLY CLIPS ABOUT: CM Punk" in text
    assert "ONLY CLIPS ABOUT" not in analyze.build_context(dict(iv, focus=""), {"duration": 10, "segments": []}, {})


def test_nothing_about_them_stops_before_the_download(cfg, claude, monkeypatch, log):
    cfg.update(analysis_mode="api", transcribe_mode="stories")
    iid = search.add(cfg, result("8", "")["url"], "Cabana shoot", "CM Punk")
    monkeypatch.setattr(screen, "fetch_captions", lambda url, cfg=None: ({"title": "Cabana shoot", "duration": 4000.0, "channel": ""},
                                                                        [(k * 5, "words") for k in range(30)]))
    monkeypatch.setattr(ingest, "download", lambda *a, **k: pytest.fail("downloaded it anyway"))
    claude.answers = {"stories": {"summary": "s", "stories": []}}
    with pytest.raises(RuntimeError, match="No real stories about CM Punk"):
        pipeline.process_interview(cfg, iid, log)
    iv = db.get_interview(iid)
    assert iv["status"] == "error" and not iv["focus"] and iv["attempts"] >= pipeline.MAX_AUTO_RETRIES
    assert not (screen.Path(iv["workdir"]) / "screen.json").exists()      # the next try is an ordinary one


def test_find_clips_in_an_interview_you_have(cfg, claude, tmp_path):
    lines = [(t, "CM Punk told me the whole story about that night in Chicago and then he walked right out.") for t in range(0, 400, 7)]
    iid = interview(cfg, tmp_path, "Owens shoot", lines, review_hidden=1)
    old, = db.add_clips(iid, [{"title": "old one", "start": 0, "end": 70}])
    base = {"speaker": "Kevin Owens", "rating": 4, "crossover": False, "hook": "", "context_card": "", "caption": "", "hashtags": [],
            "framing": "face", "why": "", "flags": [], "series": "", "repeat_of": 0, "split_at": 0, "timely": "", "gameplay_wrestlers": []}
    claude.answers = {"clips": {"interview": {"speakers": [], "summary": "", "copyright_risk": "low", "watermark": "none",
                                              "source_label": "changed"},
                                "clips": [dict(base, title="same as old", start=2, end=68), dict(base, title="new", start=200, end=270)]}}
    api = Api()
    api._cfg.update(cfg, analysis_mode="api")
    assert "error" not in api.clips_about(iid, "CM Punk")
    end = time.time() + 20
    while api.poll()["data"]["busy"] and time.time() < end:
        time.sleep(0.05)
    assert sorted(c["title"] for c in db.list_clips(iid)) == ["new", "old one"]
    iv = db.get_interview(iid)
    assert not iv["review_hidden"] and iv["source_label"] != "changed" and not iv["focus"]
    assert "ONLY CLIPS ABOUT: CM Punk" in str(claude.requests[-1]["messages"])
    api._cfg["analysis_mode"] = "paste"
    assert "API mode" in api.clips_about(iid, "CM Punk")["error"]
    assert old
