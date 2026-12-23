"""YouTube's bot check: Deno for yt-dlp, and the sign-in retry."""
import hashlib
import io
import zipfile

import pytest

from clipper import config, ingest, jobs, jsruntime, ytdlp

BOT = ("[youtube] cpYnYkcV_ek: Sign in to confirm you’re not a bot. This helps protect our community. "
       "Use --cookies-from-browser or --cookies for the authentication.")


def test_deno_is_fetched_checked_and_handed_to_yt_dlp(cfg, monkeypatch, tmp_path):
    monkeypatch.setattr(jsruntime.shutil, "which", lambda name: None)
    monkeypatch.setattr(jsruntime, "_version", lambda exe: "deno 2.9.9")
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr(jsruntime.EXE, "not really deno")
        z.writestr("../evil.txt", "nope")
    blob = buf.getvalue()
    good = f"Algorithm : SHA256\nHash      : {hashlib.sha256(blob).hexdigest().upper()}\n".encode()
    answers = {jsruntime.BASE + jsruntime.ASSET: blob, jsruntime.BASE + jsruntime.ASSET + ".sha256sum": good}
    monkeypatch.setattr(jsruntime, "_get", lambda url, timeout: answers[url])
    assert jsruntime.path() == "" and jsruntime.opts() == {}
    log = []
    exe = jsruntime.fetch(log.append)
    assert exe.endswith(jsruntime.EXE), log
    assert jsruntime.opts() == {"js_runtimes": {"deno": {"path": exe}}}
    assert not (config.APP_DIR / "evil.txt").exists() and not (tmp_path.parent / "evil.txt").exists()

    # A download that doesn't match the published checksum is thrown away.
    answers[jsruntime.BASE + jsruntime.ASSET + ".sha256sum"] = b"Hash : " + b"0" * 64
    log.clear()
    assert jsruntime.fetch(log.append) == ""
    assert "checksum" in log[-1]
    assert jsruntime.path() == exe                       # the good copy is still there


def _fake_download(monkeypatch, fail_without_cookies=True, fail_with_cookies=False):
    calls = []

    def fake(interview, log, extra=None, **kw):
        calls.append(dict(extra or {}))
        if (not extra and fail_without_cookies) or (extra and fail_with_cookies):
            raise RuntimeError("ERROR: " + BOT)
        return "source.mp4", "Rowan on CVV"
    monkeypatch.setattr(ingest, "_download", fake)
    monkeypatch.setattr(ingest.jsruntime, "ensure", lambda log=None: "deno")
    monkeypatch.setattr(ytdlp, "update", lambda log=None, preview=False: None)
    return calls


def test_bot_check_retries_with_the_cookies_file(cfg, monkeypatch, tmp_path):
    cookies = tmp_path / "cookies.txt"
    cookies.write_text("# Netscape HTTP Cookie File\n.youtube.com\tTRUE\t/\tTRUE\t0\tSID\tx\n")
    cfg.update(youtube_signin="file", youtube_cookies_file=str(cookies))
    calls = _fake_download(monkeypatch)
    log = []
    assert ingest.download({"url": "u"}, log.append, cfg) == ("source.mp4", "Rowan on CVV")
    assert calls == [{}, {"cookiefile": str(cookies)}]
    assert any("sign-in check" in l for l in log)


def test_bot_check_without_a_sign_in_says_what_to_do(cfg, monkeypatch):
    cfg["youtube_signin"] = ""
    calls = _fake_download(monkeypatch)
    with pytest.raises(RuntimeError) as e:
        ingest.download({"url": "u"}, print, cfg)
    assert len(calls) == 1
    assert "not a bot" in str(e.value) and "Settings > Posting and files" in str(e.value)


def test_locked_chrome_cookies_point_to_firefox_or_a_file(cfg):
    cfg["youtube_signin"] = "chrome"
    hint = ytdlp.signin_hint(cfg, "ERROR: Failed to decrypt with DPAPI")
    assert "Firefox or a cookies.txt file" in hint
    assert ytdlp.cookie_opts(cfg) == {"cookiesfrombrowser": ("chrome",)}
    cfg.update(youtube_signin="file", youtube_cookies_file="C:/gone/cookies.txt")
    assert ytdlp.cookie_opts(cfg) == {}
    assert "can't be found" in ytdlp.signin_hint(cfg, BOT)


def test_other_failures_dont_use_the_sign_in(cfg, monkeypatch, tmp_path):
    cookies = tmp_path / "c.txt"; cookies.write_text("x")
    cfg.update(youtube_signin="file", youtube_cookies_file=str(cookies))
    calls = []

    def fake(interview, log, extra=None, **kw):
        calls.append(extra)
        raise RuntimeError("ERROR: [youtube] x: Video unavailable")
    monkeypatch.setattr(ingest, "_download", fake)
    monkeypatch.setattr(ingest.jsruntime, "ensure", lambda log=None: "")
    monkeypatch.setattr(ytdlp, "update", lambda log=None, preview=False: None)
    with pytest.raises(RuntimeError, match="Video unavailable"):
        ingest.download({"url": "u"}, print, cfg)
    assert calls == [None]


def test_stop_still_stops(cfg, monkeypatch):
    def fake(interview, log, extra=None, **kw):
        raise jobs.Cancelled()
    monkeypatch.setattr(ingest, "_download", fake)
    monkeypatch.setattr(ingest.jsruntime, "ensure", lambda log=None: "")
    with pytest.raises(jobs.Cancelled):
        ingest.download({"url": "u"}, print, cfg)
