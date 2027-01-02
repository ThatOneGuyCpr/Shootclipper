"""YouTube hands over a link and then refuses it (HTTP 403): the other ways in, in order."""
import http.server
import threading
import time

import pytest

from clipper import ingest, jobs, ytdlp

REFUSED = "ERROR: unable to download video data: HTTP Error 403: Forbidden"
YT = {"url": "https://www.youtube.com/watch?v=d_TSAoeUZow"}


@pytest.fixture
def tries(monkeypatch):
    """Records each attempt. state["works"] picks the one that succeeds."""
    state = {"calls": [], "works": lambda extra, wait: False, "updates": [], "new": (), "error": REFUSED}

    def fake(interview, log, extra=None, wait=0, tried=None):
        state["calls"].append((extra, wait))
        tried.append("TVHTML5 137+140")
        if state["works"](extra, wait):
            return "source.mp4", "YouShoot"
        raise RuntimeError(state["error"])

    def update(log=None, preview=False):
        state["updates"].append("preview" if preview else "release")
        return "2099" if state["updates"][-1] in state["new"] else None
    monkeypatch.setattr(ingest, "_download", fake)
    monkeypatch.setattr(ingest.jsruntime, "ensure", lambda log=None: "deno")
    monkeypatch.setattr(ytdlp, "update", update)
    return state


def test_refused_link_tries_the_other_apps(cfg, tries, log):
    tries["works"] = lambda extra, wait: extra == ingest.VISION
    assert ingest.download(YT, log, cfg) == ("source.mp4", "YouShoot")
    assert [c[0] for c in tries["calls"]] == [None, ingest.VISION] and not tries["updates"]
    assert "Trying another way in" in log.text()

    tries["calls"].clear()
    tries["works"] = lambda extra, wait: extra == ingest.TV and wait == ingest.LONG_WAIT
    assert ingest.download(YT, log, cfg)
    assert len(tries["calls"]) == 3


def test_then_the_sign_in_then_newer_downloaders(cfg, tries, log, tmp_path):
    cookies = tmp_path / "c.txt"
    cookies.write_text("x")
    cfg.update(youtube_signin="file", youtube_cookies_file=str(cookies))
    tries["works"] = lambda extra, wait: extra == {"cookiefile": str(cookies)}
    assert ingest.download(YT, log, cfg) and len(tries["calls"]) == 4 and not tries["updates"]

    tries["calls"].clear()
    tries["new"] = ("preview",)
    tries["works"] = lambda extra, wait: "preview" in tries["updates"]
    assert ingest.download(YT, log, cfg)
    assert tries["updates"] == ["release", "preview"] and len(tries["calls"]) == 5


def test_when_nothing_works_it_says_what_to_do(cfg, tries, log):
    cfg["youtube_signin"] = ""
    with pytest.raises(RuntimeError) as e:
        ingest.download(YT, log, cfg)
    text = str(e.value)
    assert "VPN" in text and "YouTube sign-in" in text and "Links refused: TVHTML5 137+140" in text
    assert text.count("TVHTML5") == 1


def test_other_failures_and_other_sites_keep_to_one_try(cfg, tries, log):
    with pytest.raises(RuntimeError):
        ingest.download({"url": "https://example.com/a.mp4"}, log, cfg)
    tries["error"] = "ERROR: [youtube] x: Private video"
    with pytest.raises(RuntimeError, match="Private video"):
        ingest.download(YT, log, cfg)
    assert len(tries["calls"]) == 2 and "preview" not in tries["updates"]


def test_yt_dlp_still_knows_the_apps_we_name():
    with ytdlp.session():
        from yt_dlp.extractor.youtube._base import INNERTUBE_CLIENTS
    for route in (ingest.VISION, ingest.TV):
        assert route["extractor_args"]["youtube"]["player_client"][0] in INNERTUBE_CLIENTS


def test_the_real_downloader_waits_out_a_held_link(tmp_path):
    """Real yt-dlp and a real server that refuses the file until its time comes."""
    opens = time.time() + 2

    class Held(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            ok = time.time() >= opens
            self.send_response(200 if ok else 403)
            self.send_header("Content-Length", "4" if ok else "0")
            self.end_headers()
            if ok:
                self.wfile.write(b"data")
    web = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Held)
    threading.Thread(target=web.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{web.server_address[1]}/videoplayback?c=TVHTML5"

    def run(wait):
        tried = []
        with ytdlp.session() as yt_dlp, yt_dlp.YoutubeDL({"quiet": True, "logger": ingest._Notes(),
                                                          "outtmpl": str(tmp_path / "s.%(ext)s")}) as ydl:
            ydl.add_post_processor(ingest._before_download(yt_dlp, wait, tried), when="before_dl")
            ydl.process_ie_result({"id": "x", "title": "t", "url": url, "ext": "mp4", "format_id": "18",
                                   "available_at": int(time.time()), "extractor_key": "Youtube", "extractor": "youtube"})
        return tried
    with pytest.raises(Exception) as e:
        run(0)
    assert ytdlp.refused(e.value)
    assert run(4) == ["TVHTML5 18"]
    assert (tmp_path / "s.mp4").read_bytes() == b"data"

    threading.Timer(0.5, jobs.request).start()          # Stop works during the wait
    start = time.time()
    try:
        with pytest.raises(jobs.Cancelled):
            run(60)
    finally:
        jobs.reset()
    assert time.time() - start < 5
    web.shutdown()


def test_a_different_failure_on_one_route_doesnt_end_the_search(cfg, tries, log, monkeypatch, tmp_path):
    cookies = tmp_path / "c.txt"
    cookies.write_text("x")
    cfg.update(youtube_signin="file", youtube_cookies_file=str(cookies))
    seen = []

    def fake(interview, log, extra=None, wait=0, tried=None):
        seen.append(extra)
        if extra == ingest.VISION:
            raise RuntimeError("ERROR: [youtube] x: Requested format is not available")
        if extra == {"cookiefile": str(cookies)} and len(seen) > 4:
            return "source.mp4", "ok"
        raise RuntimeError(REFUSED if extra is None else "ERROR: Requested format is not available")
    monkeypatch.setattr(ingest, "_download", fake)
    with pytest.raises(RuntimeError, match="VPN|refused"):
        ingest.download(YT, log, cfg)
    assert seen == [None, ingest.VISION, ingest.TV, {"cookiefile": str(cookies)}]


def test_a_leftover_half_is_never_taken_for_the_video(tmp_path, monkeypatch, log):
    (tmp_path / "source.f137.mp4").write_bytes(b"picture only")
    from contextlib import contextmanager

    class Fake:
        class postprocessor:
            PostProcessor = object

        class YoutubeDL:
            def __init__(self, opts):
                pass

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

            def add_post_processor(self, *a, **k):
                pass

            def extract_info(self, url, download):
                (tmp_path / "source.mp4").write_bytes(b"whole")
                return {"title": "YouShoot"}

    @contextmanager
    def session():
        yield Fake
    monkeypatch.setattr(ytdlp, "session", session)
    path, _ = ingest._download({"url": YT["url"], "workdir": str(tmp_path)}, log)
    assert path.name == "source.mp4" and not (tmp_path / "source.f137.mp4").exists()
