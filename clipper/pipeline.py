"""Runs the steps in order. Used by the GUI and by autopilot.py (scheduled runs).

Interview status flow:
  queued -> downloaded -> transcribed -> prepped -> analyzed -> done
  (needs_paste when analysis mode is Paste; error on failure)

Stop (jobs.Cancelled) unwinds without marking anything as failed: finished steps
stay finished, so pressing Make clips again picks up where it stopped.
"""
import json
import time
import traceback
from pathlib import Path

from . import (analyze, blocklist, cleanup, config, db, gameplay, ingest, jobs, models, news, parts, proof, render, screen,
               signals, transcribe, twokbin, util)

MAX_AUTO_RETRIES = 2  # Make clips retries a failed interview this many times, then skips it

STEP_ORDER = ["queued", "downloaded", "transcribed", "prepped", "analyzed", "done"]


def ready_dir(cfg):
    d = Path(cfg["workspace"]) / "Ready to post"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _at_least(status, target):
    try:
        return STEP_ORDER.index(status) >= STEP_ORDER.index(target)
    except ValueError:
        return False


def current_news_text(cfg):
    return news.topics_text(news.load_news(cfg)) if news.load_news(cfg) else ""


def _no_step(name, state):
    pass


def wants_screening(cfg, iv):
    """Screening reads YouTube captions with Claude, so it needs a link and API mode."""
    return bool(iv.get("url")) and cfg.get("analysis_mode") == "api" \
        and cfg.get("transcribe_mode", "stories") == "stories"


class NothingAboutIt(RuntimeError):
    """The captions hold no stories about what was searched for."""


def story_sections(cfg, iv, wd, log, step=_no_step):
    """Find this interview's story sections from its captions (once; saved as screen.json).
    Returns [[start, end], ...] for Whisper, or [] to transcribe everything."""
    if not wants_screening(cfg, iv):
        step("screen", "skip")
        return []
    result = screen.load(wd)
    if result is None:
        step("screen", "active")
        log("🔎 Reading the captions to find the stories…")
        try:
            result = screen.screen_url(cfg, iv["url"], focus=iv.get("focus") or "")
        except jobs.Cancelled:
            raise
        except Exception as e:
            result = {"available": False, "reason": str(e)[:160]}
        screen.save(wd, result)
        if result.get("available"):
            db.update_interview(iv["id"], cost=(iv.get("cost") or 0) + (result.get("cost") or 0))
        if result.get("title") and iv["title"] == iv.get("url"):
            db.update_interview(iv["id"], title=result["title"], duration=result.get("duration") or 0)
        step("screen", "done")
    else:
        step("screen", "skip")
    if not result.get("available"):
        log(f"   {result.get('reason') or 'captions unavailable'}; transcribing the whole interview")
        return []
    secs = screen.sections(result.get("stories") or [], result.get("duration") or 0)
    if not secs and iv.get("focus"):
        # Don't spend an hour downloading and transcribing it. The next try is an ordinary one.
        db.update_interview(iv["id"], focus="", pick_reason="")
        (Path(wd) / "screen.json").unlink(missing_ok=True)
        raise NothingAboutIt(f"No real stories about {iv['focus']} in this one. Try again makes clips from the rest of it.")
    if not secs:
        log("   no clear stories in the captions; transcribing the whole interview to be sure")
        return []
    log(f"   {result.get('story_count', 0)} stories found, about {result.get('story_minutes', 0):g} min "
        f"of a {util.ts(result.get('duration') or 0)} interview")
    return secs


def process_interview(cfg, iid, log, progress=lambda p: None, step=_no_step):
    """Bring one interview as far as analysis. Safe to call repeatedly; skips finished steps.
    step(name, state) reports progress to the UI: screen / download / transcribe / analyze."""
    iv = db.get_interview(iid)
    wd = Path(iv["workdir"])
    cur = "screen"
    if iv["source_path"] and not Path(iv["source_path"]).exists():
        if not iv.get("url"):
            db.update_interview(iid, status="error", attempts=MAX_AUTO_RETRIES,
                                error="The video file was moved or deleted.")
            step("download", "error")
            raise RuntimeError(f"The video file for “{iv['title']}” was moved or deleted: "
                               f"{iv['source_path']}")
        db.update_interview(iid, source_path="")  # cleaned up earlier: download again
        iv = db.get_interview(iid)
    try:
        # 0. first pass over the captions (only needed until there's a transcript)
        data = transcribe.load(wd)
        sections = story_sections(cfg, iv, wd, log, step) if data is None else []
        if data is not None:
            step("screen", "skip")
        iv = db.get_interview(iid)

        # 1. download
        jobs.check()
        cur = "download"
        if iv["source_path"]:
            step("download", "skip")
        else:
            step("download", "active")
            log(f"⬇ Downloading {iv['url']}")
            path, title = ingest.download(iv, log)
            info = util.probe(path)
            db.update_interview(iid, source_path=str(path), title=title,
                                duration=info["duration"], status="downloaded")
            iv = db.get_interview(iid)
            log(f"   got “{title}” ({util.ts(info['duration'])}, {info['width']}x{info['height']})")
            why = blocklist.reason("", title)
            if why:
                log(f"   ⚠ This looks like a promotion's own show ({why}). Clips from it are likely to be taken down.")
            if info["has_video"] and info["height"] < 700:
                log("   ⚠ YouTube only offered a low-resolution copy, so clips from this one will look soft.")
            step("download", "done")

        # 2. transcribe
        jobs.check()
        cur = "transcribe"
        step("transcribe", "active" if data is None or not (wd / "energy.json").exists() else "skip")
        if data is None:
            log(f"✎ Transcribing “{iv['title']}”")
            data = transcribe.transcribe(iv["source_path"], iv["title"], wd, cfg, log, progress,
                                         ranges=sections)
            db.update_interview(iid, status="transcribed")
        progress(1.0)

        # 3. local signals
        jobs.check()
        if not (wd / "energy.json").exists():
            log("   mapping audio energy and frames…")
            signals.energy_map(iv["source_path"], wd)
            if util.probe(iv["source_path"])["has_video"]:
                signals.contact_sheet(iv["source_path"], wd)
            db.update_interview(iid, status="prepped")
            step("transcribe", "done")
        iv = db.get_interview(iid)

        # 4. analysis
        jobs.check()
        cur = "analyze"
        if iv["status"] in ("analyzed", "done"):
            step("analyze", "skip")
            return iv
        step("analyze", "active")
        if cfg.get("analysis_mode") == "paste":
            step("analyze", "wait")
            db.update_interview(iid, status="needs_paste")
            log("   ready for Claude: use “Copy packet”, paste into your Project, then “Paste reply”.")
            return db.get_interview(iid)
        energy = util.read_json(wd / "energy.json", {})
        contact = wd / "contact_sheet.jpg"
        result, cost = analyze.run_api(iv, data, energy, contact if contact.exists() else None,
                                       models.main(cfg), log, current_news_text(cfg),
                                       notes=screen.load(wd), learn=cfg.get("learn_from_views", True),
                                       minute_rule=cfg.get("minute_rule", True))
        n = analyze.ingest_result(iv, data, result, cfg)
        if n == 0 and data.get("partial") and not iv.get("focus"):
            # The first pass pointed at the wrong places. Fall back to the full transcript once.
            log("   no usable clips in the story sections; transcribing the whole interview instead")
            step("transcribe", "active")
            data = transcribe.transcribe(iv["source_path"], iv["title"], wd, cfg, log, progress)
            step("transcribe", "done")
            result, more = analyze.run_api(iv, data, energy, contact if contact.exists() else None,
                                           models.main(cfg), log, current_news_text(cfg),
                                           learn=cfg.get("learn_from_views", True),
                                           minute_rule=cfg.get("minute_rule", True))
            cost += more
            n = analyze.ingest_result(iv, data, result, cfg)
        db.update_interview(iid, status="analyzed", review_hidden=0, cost=(iv.get("cost") or 0) + cost, error="",
                            attempts=0)
        log(f"✓ {n} clip ideas{' about ' + iv['focus'] if iv.get('focus') else ''} from “{iv['title']}”")
        step("analyze", "done")
        return db.get_interview(iid)
    except Exception as e:
        if isinstance(e, jobs.Cancelled) or jobs.requested():
            step(cur, "stopped")
            raise jobs.Cancelled() from None
        step(cur, "error")
        db.update_interview(iid, status="error", error=str(e)[:500],
                            attempts=(iv.get("attempts") or 0) + 1)
        log(f"✗ {iv['title']}: {e}")
        if isinstance(e, NothingAboutIt):
            db.update_interview(iid, attempts=MAX_AUTO_RETRIES)     # yours to retry, not Make clips'
            raise
        log(traceback.format_exc(limit=2))
        raise


def clips_about(cfg, iid, term, log, step=_no_step):
    """Look through an interview you already have for clips about one thing, and add them to its
    suggestions. Returns how many were new."""
    iv = db.get_interview(iid)
    wd = Path(iv["workdir"])
    data = transcribe.load(wd)
    if not data:
        raise RuntimeError("That interview isn't transcribed yet. Use Make clips on it first.")
    if not iv["source_path"] or not Path(iv["source_path"]).exists():
        if not iv.get("url"):
            raise RuntimeError("That interview's video file was moved or deleted, so no clips can be cut from it.")
        step("download", "active")
        log(f"⬇ The video was cleaned up, so downloading it again: {iv['title']}")
        path, _ = ingest.download(iv, log)
        db.update_interview(iid, source_path=str(path))
        step("download", "done")
    jobs.check()
    step("analyze", "active")
    log(f"🔎 Looking for clips about {term} in “{iv['title']}”")
    contact = wd / "contact_sheet.jpg"
    result, cost = analyze.run_api(dict(iv, focus=term), data, util.read_json(wd / "energy.json", {}),
                                   contact if contact.exists() else None, models.main(cfg), log, current_news_text(cfg),
                                   learn=cfg.get("learn_from_views", True), minute_rule=cfg.get("minute_rule", True))
    n = analyze.ingest_result(iv, data, result, cfg, add=True)
    status = "analyzed" if n or iv["status"] in ("analyzed", "done") else iv["status"]
    db.update_interview(iid, status=status, cost=(iv.get("cost") or 0) + cost, **({"review_hidden": 0} if n else {}))
    log(f"✓ {n} new clip{'' if n == 1 else 's'} about {term} in Review" if n else
        f"☞ Nothing new about {term} there makes a good clip")
    step("analyze", "done")
    return n


def packet_for(cfg, iid):
    iv = db.get_interview(iid)
    wd = Path(iv["workdir"])
    data = transcribe.load(wd)
    energy = util.read_json(wd / "energy.json", {})
    return (analyze.build_packet(iv, data, energy, current_news_text(cfg), cfg.get("minute_rule", True)),
            wd / "contact_sheet.jpg")


def accept_pasted(cfg, iid, text):
    iv = db.get_interview(iid)
    data = transcribe.load(iv["workdir"])
    result = analyze.parse_reply(text)
    n = analyze.ingest_result(iv, data, result, cfg)
    db.update_interview(iid, status="analyzed", review_hidden=0, error="")
    return n


def match_gameplay(cfg, clip):
    return parts.pick(cfg, clip)


def choose_layout(cfg, clip, iv, data, log):
    """Autopilot's framing decision. Alternate mode gives you an even A/B split to compare.
    Returns "split", "face", or "bin" (the clip should have 2K, but there's no capture yet:
    it waits in the 2K bin until you record one)."""
    mode = cfg.get("framing_mode", "alternate")
    if mode == "face only" or clip["framing"] == "wide":
        return "face"
    if mode == "alternate":
        done = db.list_clips(statuses=["rendered", "scheduled", "posted"])
        n_split = sum(1 for c in done if c["framing"] == "split")
        if n_split > len(done) - n_split:
            return "face"
    game = match_gameplay(cfg, clip) if cfg.get("gameplay_dir") else ""
    if game:
        db.update_clip(clip["id"], framing="split", gameplay=game, gameplay_pinned=0)
        return "split"
    if cfg.get("no_2k_match", "bin") == "bin":
        return "bin"
    log(f"      no 2K match for “{clip['title']}”")
    return "face"


def render_ready_bin(cfg, log):
    """Render 2K-bin clips whose capture has turned up in the 2K folder since."""
    outs = []
    for cid in twokbin.ready(cfg):
        c = db.get_clip(cid)
        if c["status"] != twokbin.STATUS:
            continue                     # removed while an earlier one was rendering
        log(f"🎮 Found 2K footage for “{c['title']}” ({Path(c['gameplay']).name}); rendering it")
        db.update_clip(cid, status="approved", framing="split")
        try:
            jobs.check()
            outs.append(render_clip(cfg, cid, log))
        except jobs.Cancelled:
            raise
        except Exception as e:
            db.update_clip(cid, status=twokbin.STATUS)
            log(f"✗ render failed for “{c['title']}”: {e}")
    return outs


def ensure_source(iv, log):
    """Re-download an interview's video if cleanup removed it. Returns the fresh row."""
    if iv["source_path"] and Path(iv["source_path"]).exists():
        return iv
    if not iv.get("url"):
        raise RuntimeError("This interview's video file is gone, and there's no link to download it again.")
    log(f"⬇ The video for “{iv['title']}” was cleaned up; downloading it again")
    path, _ = ingest.download(iv, log)
    db.update_interview(iv["id"], source_path=str(path))
    return db.get_interview(iv["id"])


def render_clip(cfg, clip_id, log):
    clip = db.get_clip(clip_id)
    iv = ensure_source(db.get_interview(clip["interview_id"]), log)
    data = transcribe.load(iv["workdir"])
    if data:    # a clip stretched past a story section still gets captions
        try:
            data = transcribe.cover(iv["source_path"], iv["title"], iv["workdir"], cfg, data,
                                    clip["start"], clip["end"], log)
        except jobs.Cancelled:
            raise
        except Exception as e:
            log(f"   couldn't transcribe the extra stretch ({str(e)[:100]}); captions may stop early")
    if clip["framing"] == "split" and not (clip.get("gameplay") and Path(clip["gameplay"]).exists()):
        game = match_gameplay(cfg, clip)
        if game:
            db.update_clip(clip_id, gameplay=game, gameplay_pinned=0)
            clip = db.get_clip(clip_id)
    if clip["framing"] == "split" and clip.get("gameplay"):
        clip["gameplay_extra"] = gameplay.siblings(cfg.get("gameplay_dir", ""), clip["gameplay"],
                                                   clip, parts.avoid(cfg, clip))
    clip["gameplay_after"] = parts.seconds_after(clip)
    if clip.get("part") and not parts.partner(clip):
        clip["part"] = 0                 # the other part was rejected: no "Part 1" label on its own
    log(f"🎬 Rendering “{clip['title']}” ({util.ts(clip['end'] - clip['start'])})")
    data = proof.ensure(cfg, iv, clip, data, log)
    report = {}
    clip["_report"] = report
    out = render.render_clip(cfg, iv, clip, data, ready_dir(cfg), log)
    if cfg.get("cold_open") and render.teaser_span(clip):
        try:
            render.add_cold_open(cfg, iv, clip, data, out, log, report.get("game_start"))
        except jobs.Cancelled:
            raise
        except Exception as e:
            log(f"      cold open skipped ({str(e)[:100]})")
    _replace_old_output(clip_id, clip.get("output_path") or "", out)
    # A re-render of a scheduled or posted clip keeps its slot and history.
    keep = clip["status"] if clip["status"] in ("scheduled", "posted") else "rendered"
    db.update_clip(clip_id, status=keep, output_path=str(out), made_with=json.dumps(recipe(cfg, db.get_clip(clip_id))))
    log(f"   saved {out.name}")
    return out


def recipe(cfg, clip):
    """What a clip's video depends on, so a change made after rendering can be noticed."""
    split = clip.get("framing") == "split"
    return {"length": [round(clip["start"], 1), round(clip["end"], 1)], "framing": clip.get("framing") or "face",
            "2K match": Path(clip["gameplay"]).name if split and clip.get("gameplay") else "",
            "opening text": (clip.get("hook") or "").strip() if render.shows_hook(cfg, clip) else "",
            "speaker": (clip.get("speaker") or "").strip() if cfg.get("name_plate", True) else ""}


def changed_since_render(cfg, clip):
    """What's different now from when the video was made: ["length", "2K match"], or [] (also for
    clips rendered before this was kept)."""
    try:
        was = json.loads(clip.get("made_with") or "")
    except ValueError:
        return []
    now = recipe(cfg, clip)
    return [k for k in now if k in was and was[k] != now[k]]


PREVIEW_SECONDS = 10


def preview_path(cfg, clip_id):
    return Path(cfg["workspace"]) / ".previews" / f"{int(clip_id)}.mp4"


def preview_clip(cfg, clip_id, log):
    """The first ten seconds at low quality: enough to judge captions, framing and the 2K match
    without waiting for the whole clip. Changes nothing about the clip itself."""
    clip = db.get_clip(clip_id)
    iv = ensure_source(db.get_interview(clip["interview_id"]), log)
    data = transcribe.load(iv["workdir"])
    if clip["framing"] == "split" and not (clip.get("gameplay") and Path(clip["gameplay"]).exists()):
        clip["gameplay"] = match_gameplay(cfg, clip)
    if clip["framing"] == "split" and clip.get("gameplay"):
        clip["gameplay_extra"] = gameplay.siblings(cfg.get("gameplay_dir", ""), clip["gameplay"], clip,
                                                   parts.avoid(cfg, clip))
    clip["gameplay_after"] = parts.seconds_after(clip)
    if clip.get("part") and not parts.partner(clip):
        clip["part"] = 0                 # the other part was rejected: no "Part 1" label on its own
    log(f"Quick preview of “{clip['title']}”")
    data = proof.ensure(cfg, iv, clip, data, log)
    clip["preview"] = PREVIEW_SECONDS
    dst = preview_path(cfg, clip_id)
    made = render.render_clip(cfg, iv, clip, data, dst.parent / "work", log)
    made.with_suffix(".txt").unlink(missing_ok=True)
    try:
        made.replace(dst)
    except PermissionError:
        raise RuntimeError("The last preview is still open in the player. Switch to Source and try again.")
    for old in dst.parent.glob("*.mp4"):                    # previews are throwaway
        if time.time() - old.stat().st_mtime > 3 * 86400:
            old.unlink(missing_ok=True)
    return dst


def _replace_old_output(clip_id, old, new):
    """After a re-render under a different file name, remove the old video and caption file
    and carry the chosen cover over, so Ready to post doesn't collect stale copies."""
    if not old or Path(old).resolve() == Path(new).resolve():
        return
    old = Path(old)
    cover = old.with_suffix(".cover.jpg")
    if cover.exists():
        try:
            dst = Path(new).with_suffix(".cover.jpg")
            cover.replace(dst)
            db.update_clip(clip_id, cover=str(dst))
        except OSError:
            pass
    for f in (old, old.with_suffix(".txt")):
        try:
            f.unlink(missing_ok=True)
        except OSError:
            pass        # open somewhere; it's only a stale copy


def render_approved(cfg, log, interview_id=None):
    outs = []
    for c in db.list_clips(interview_id, statuses=["approved"]):
        if db.get_clip(c["id"])["status"] != "approved":
            continue
        try:
            outs.append(render_clip(cfg, c["id"], log))
        except jobs.Cancelled:
            raise
        except Exception as e:
            log(f"✗ render failed for “{c['title']}”: {e}")
    return outs


def auto_pick_and_render(cfg, iid, log):
    clips = db.list_clips(iid, statuses=["suggested"])
    if not clips:
        log("   no suggestions to render")
        return []
    want = int(cfg.get("auto_clips", 2))
    floor = int(cfg.get("auto_min_rating", 4))
    # Story strength first; timeliness and crossover break ties.
    clips.sort(key=lambda c: (c["rating"], c["why"].startswith("[Timely"), c["crossover"]),
               reverse=True)
    seconds = {c["part_group"]: c for c in clips if c.get("part") == 2}
    clips = [c for c in clips if c.get("part") != 2 or not any(
        o["id"] == c["part_group"] for o in clips)]       # Part 2 goes wherever its Part 1 goes
    held = []
    for c in clips:
        if c.get("repeat_of"):
            held.append(f"“{c['title']}” retells a story you already have")
        elif render.too_short(cfg, c):
            held.append(f"“{c['title']}” runs {util.ts(render.final_length(cfg, c))}, under a minute")
    ok = [c for c in clips if not c.get("repeat_of") and not render.too_short(cfg, c)]
    chosen = [c for c in ok if c["rating"] >= floor][:want] or ok[:1]
    chosen = [p for c in chosen for p in ([c, seconds[c["id"]]] if c.get("part") == 1 and c["id"] in seconds else [c])]
    for h in held[:4]:
        log(f"   not rendering {h}. It's still in Review.")
    if not chosen:
        log("   nothing left to render on its own. Check Review for the clips above.")
        db.update_interview(iid, status="done")
        return []
    outs = []
    data = transcribe.load(db.get_interview(iid)["workdir"])
    for c in chosen:
        if db.get_clip(c["id"])["status"] == "rejected":
            continue
        if choose_layout(cfg, db.get_clip(c["id"]), db.get_interview(iid), data, log) == "bin":
            twokbin.add([c["id"]])
            log(f"🎮 “{c['title']}” needs {twokbin.matchup(db.get_clip(c['id']))} in 2K. "
                "It's waiting in the 2K bin.")
            continue
        db.update_clip(c["id"], status="approved")
        try:
            jobs.check()
            outs.append(render_clip(cfg, c["id"], log))
        except jobs.Cancelled:
            raise
        except Exception as e:
            log(f"✗ render failed for “{c['title']}”: {e}")
    db.update_interview(iid, status="done")
    return outs


def resumable(log):
    """The oldest interview Make clips should continue: anything queued or part-done, plus
    failed ones that haven't failed MAX_AUTO_RETRIES times yet."""
    for i in reversed(db.list_interviews()):  # list is newest-first
        st = i["status"]
        if st in ("analyzed", "done", "needs_paste", "archived"):
            continue
        if st == "error":
            if (i.get("attempts") or 0) >= MAX_AUTO_RETRIES:
                continue
            log(f"↻ Trying “{i['title']}” again (it stopped with an error last time)")
        return i["id"]
    return None


def fresh_picks(cfg):
    """Found interviews you haven't used or turned down yet."""
    used = {ingest.video_key(i["url"]) for i in db.list_interviews() if i.get("url")}
    gone = news.dismissed(cfg)
    rules = blocklist.load()     # also hides finds from before a source was blocked
    return [p for p in news.load_picks(cfg) if ingest.video_key(p["url"]) not in used and p["url"] not in gone
            and not blocklist.reason(p.get("channel", ""), p.get("title", ""), rules)]


def find_candidates(cfg, log, more=False):
    """Make sure there are interviews to choose from. Returns them."""
    fresh = [] if more else fresh_picks(cfg)
    if len(fresh) >= 3:
        return fresh
    n = news.load_news(cfg)
    if not n:
        return fresh
    news.discover(cfg, n, log)
    return fresh_picks(cfg)


def queue_pick(cfg, url):
    p = next((p for p in news.load_picks(cfg) if p["url"] == url), None)
    if not p:
        raise ValueError("That suggestion is no longer in the list.")
    iid = ingest.add_url(cfg, p["url"], "None / unknown")
    db.update_interview(iid, title=p["title"], pick_reason=p["why"], topic=p.get("topic", ""),
                        duration=p.get("duration") or 0, era=p.get("era") or "")
    if p.get("screen"):      # already screened when it was found: no need to do it again
        screen.save(db.get_interview(iid)["workdir"], dict(p["screen"], available=True))
    return iid


def auto_choice(cfg, picks, lookback=6):
    """The top pick of whichever era is behind its share over the last few interviews."""
    share = news.OLD_SCHOOL_SHARE.get(cfg.get("old_school_share", "half"), news.OLD_SCHOOL_SHARE["half"])[0]
    recent = [i.get("era") for i in db.list_interviews() if i.get("era")][:lookback]
    want_old = sum(1 for e in recent if e == "old_school") < share * (len(recent) + 1)
    match = [p for p in picks if (p.get("era") == "old_school") == want_old]
    return match[0] if match else picks[0]


def next_source(cfg, log):
    """Automatic choice: something you queued or a part-done interview first; otherwise the
    top found interview."""
    iid = resumable(log)
    if iid:
        return iid
    if cfg.get("analysis_mode") == "paste":
        return None
    fresh = find_candidates(cfg, log)
    if not fresh:
        return None
    p = auto_choice(cfg, fresh)
    log(f"➜ Picked: {p['title']} ({p['channel']}). {p['why']}")
    return queue_pick(cfg, p["url"])


def go(cfg, log, progress=lambda p: None, step=_no_step, iid=None, ask=False):
    """The one button: news check -> choose a source -> process -> render the best clips.

    iid: process this interview (from a Make clips button on a card or a found interview).
    ask: with nothing queued, find interviews and stop so you can choose one, instead of
         picking automatically. The daily run never asks.
    """
    db.init()
    binned = render_ready_bin(cfg, log) if iid is None else []
    if iid is None:
        iid = resumable(log)
    if iid is None:
        if cfg.get("analysis_mode") == "api" and not news.news_is_fresh(cfg):
            try:
                news.scout(cfg, log)
            except jobs.Cancelled:
                raise
            except Exception as e:
                log(f"   news scout skipped: {e}")
        jobs.check()
        if ask and cfg.get("analysis_mode") == "api":
            found = find_candidates(cfg, log)
            if found:
                log(f"☞ Found {len(found)} interviews. Pick one under Found interviews and press "
                    "Make clips on it.")
            else:
                log("No interviews found. Paste a link, or press Find more.")
            return []
        iid = next_source(cfg, log)
    if iid is None:
        if not binned:
            log("Nothing queued. Paste a link, add a file, or switch to API mode for automatic picks.")
        return binned
    iv = process_interview(cfg, iid, log, progress, step)
    if iv["status"] != "analyzed":
        return binned
    step("render", "active")
    waiting = len(twokbin.clips())
    outs = binned + auto_pick_and_render(cfg, iid, log)
    step("render", "done" if outs or len(twokbin.clips()) > waiting else "error")
    if outs:
        log(f"★ Done. {len(outs)} clip(s) in “Ready to post”. Review them before posting.")
    try:
        cleanup.run(cfg, log)
    except Exception as e:
        log(f"   cleanup skipped: {e}")
    return outs
