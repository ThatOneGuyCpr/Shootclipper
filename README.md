# Shoot Clipper

Press **Make clips** and it finds a timely wrestling interview, transcribes it, has Claude pick the best moments, and renders finished 9:16 TikToks into a `Ready to post` folder.

## Install

1. Download the newest `ShootClipper-Setup-….exe` from the [Releases page](https://github.com/ThatOneGuyCpr/Shootclipper/releases/latest) and run it. Windows may say "Windows protected your PC" because the installer isn't code-signed: press **More info**, then **Run anyway**.
2. Open Shoot Clipper from the Start menu or the desktop shortcut. ffmpeg comes built in, so there's nothing else to install.
3. In the app, open **Settings** (changes save as you make them):
   - Paste your Claude API key and press **Save** (create one at platform.claude.com under API keys, and add a few dollars of credit under Billing).
   - Point **2K captures folder** at your recordings and check **2K speed** (2x by default).
4. Optional: under **Daily run**, pick a time like 16:00 and press **Turn on** so clips are waiting when you get home.

The window uses Microsoft Edge WebView2, which is already on Windows 11 and current Windows 10. If the window can't open, the app opens in your browser instead and works the same way.

The first transcription downloads the Whisper model (about 0.5 GB on CPU, 1.6 GB for the GPU model). After that it works offline.

## Daily use

**Make clips** finishes anything you've queued first (including an interview that stopped with an error; it gets two more tries before it waits for you). With nothing queued, it checks this week's wrestling news, searches YouTube for interviews full of stories, and lists them under **Found interviews** on Home. Each one shows a thumbnail (click it to watch on YouTube), the channel, views, and what stories it likely holds. Press **Make clips** on the one you want; **Queue** saves it for later, and **Not this** hides it for good. **Find more** searches again.

Once an interview is chosen, it downloads, transcribes, has Claude pick the best stories, renders the top clips (2 by default) and opens the folder. Then you watch them, tweak anything in **Review** if needed, and upload.

Prefer the old behavior? Settings > Make clips > **Choosing interviews** > Pick the best one automatically. The daily run always picks on its own.

**Stop**: while anything runs, Make clips turns into **Stop** (there's one in the bottom bar too). Whatever finished is kept, so a stopped transcription starts over but a finished download doesn't, and Make clips picks up from there.

To use a specific video, paste its link on **Home** (or **Add files…**), choose its source preset if it has a burned-in watermark, and press Make clips.

## Finding the stories before the long wait

Transcribing is the slow part: a two-hour interview takes about 40 minutes on a CPU. So before anything is downloaded, Shoot Clipper reads YouTube's own captions for the video (a couple of seconds) and has a small, cheap Claude model mark where the stories are. That does two things:

- **Post.** The Post screen is for uploading the week in one go. **Fill open slots** gives finished clips the week's posting times; then each clip has buttons to open TikTok's upload page and copy the file path, caption and time. Press **Scheduled on TikTok, next clip** and it moves on; the clip counts as posted once its time passes. Every clip gets a final check first (black frames, silence, length, wrong 2K match, typos), because a post scheduled on TikTok can't be edited.
- **Record in OBS.** Press **Record in OBS** on a matchup in the 2K bin, play the match, and stop it in the app, in OBS or with an OBS hotkey. The recording is named and attached to every clip that needs it. Needs OBS 28 or newer with Tools > WebSocket Server Settings > Enable WebSocket server ticked. The file is named after the matchup, even if OBS saves straight into your 2K folder under a date. If OBS saves somewhere else, its own copy is left alone.
- **Search** (Ctrl+F). Type a wrestler, feud or place to see your clips that feature it, moments in downloaded interviews that aren't clips yet, and interviews on YouTube, with how often the name comes up in each one's captions. Searching is free. **Make clips** on a result, or **Find clips** in an interview you have, only makes clips about what you searched for (`clipper/search.py`).
- **Week.** Every posting slot for the next seven days, the clip that fills it (or could), and what's left to do in order: record, render, review, schedule, upload. Nothing is scheduled until you press Fill (`clipper/planner.py`).
- **Recording session.** **Record all matches** in the 2K bin works through every matchup, the ones that finish the most clips first. Start and stop from the app or with an OBS hotkey from inside the game; each recording is saved to the matchup that's up and the next one comes up, with a Windows notification saying who's next. **Redo last** replaces a bad take, and anything under 20 seconds is treated as a slip.
- **Import TikTok stats** (Library) reads view counts and average watch time from a TikTok Studio download (.xlsx or .csv), shows which clips it matched, and saves the ones you leave ticked. It needs a file with a row per video, not the daily totals (`clipper/tiktokstats.py`).
- **Wrong recording?** In the 2K bin, **Wrong one?** takes a recording off a matchup. Pick the matchup it really is, or type who's in it, and the file is renamed so it's found for them; it isn't matched to the old clips again.
- **Two parts.** **Split in two** in Review turns a long story into Part 1 and Part 2 at a pause near the middle. Claude can also suggest it for stories over two and a half minutes. Part 2 is always scheduled right after Part 1. **Unsplit** puts the two back together until one is scheduled.
- **Refused YouTube downloads (403)** are retried through YouTube's other apps, then your YouTube sign-in, then a newer yt-dlp (`clipper/ingest.py`).
- **2K for two-part clips**: one match running across both parts, or a match each with its own finish. Switch it per story in Review, or set the default in Settings (`clipper/parts.py`).
- **Its own title bar** in the app's light and dark colors (`clipper/winframe.py`). If it can't be set up on a PC, the standard Windows bar stays.
- **Clear an interview from Review** with the X beside its name. Unfinished clips are rejected; finished ones stay in Library. Opening the interview from Home brings it back.
- **Quick preview** renders the first 10 seconds at low quality. **Suggest three** writes three opening lines for the top of the video.
- **Newest models.** The app follows the newest Sonnet (or Opus) at the same level, and goes back to the last one if a new model turns a request down.
- **Over a minute.** TikTok's Creator Rewards only pays on videos over a minute, so Claude aims for 62 seconds or more, Review tags anything shorter (counting the context card and cold open), and Make clips won't render a short one on its own. Turn it off in Settings > Make clips.
- **No repeats.** Claude sees the stories you've already made and marks a retelling (the same story from another shoot) as a repeat. Repeats stay in Review but Make clips won't render them on its own.
- **Graphics card rendering.** Renders and preview copies use your graphics card's encoder (AMD, NVIDIA or Intel) when it passes a quick test, and fall back to the processor if it ever fails. Settings > Rendering and transcription shows which one is in use.
- **YouTube's bot check.** yt-dlp needs Deno (a JavaScript runtime) to work with YouTube, so the app downloads its own copy the first time (about 45 MB, checked against Deno's published checksum) and refreshes it monthly. If YouTube still says "Sign in to confirm you're not a bot", set Settings > Posting and files > YouTube sign-in: a cookies.txt file from the "Get cookies.txt LOCALLY" extension works best (Chrome, Edge and Brave lock their cookies on Windows). It's only used when YouTube asks, and a spare Google account is safest.
- **Backups.** Settings > Backup saves your settings, lists and clip history to one file and restores it later (videos aren't included). A copy is also made every week in the backups folder.
- **Old shoots in the mix.** Each search also digs up old shoot interviews (RF Video, Kayfabe Commentaries, YouShoot and the like, roughly 10 to 20 years old), rotating through a list of veterans. They're tagged **Old school** in Found interviews. Settings > Make clips > Old-school interviews sets the share (a third, half or two thirds); Settings > Old-school names edits the list. No show gets more than two spots in a batch, and interviews whose video was deleted drop off Your interviews.
- **Found interviews show what's in them.** Each one lists how many stories it holds and names the best ones, so you can choose on substance. Interviews with no real stories are dropped before you see them.
- **Only the story sections are transcribed.** Whisper runs on those stretches (with half a minute either side) instead of the whole interview, which usually cuts the wait by well over half.

If you later drag a clip's edges past a transcribed section, the missing part is transcribed when you render, or press **Transcribe more around this clip** in Review. Videos without captions, and files you add yourself, are transcribed in full as before. To always transcribe everything: Settings > Transcription > **Transcribe** > The whole interview.

## What it looks for

Stories come first: anecdotes told by someone who was there, with a setup and a payoff (backstage fights, ribs, firings, road stories, how a famous moment really happened). Any era counts. Timeliness gives a good story a boost but doesn't rescue a weak one, and opinions, hot takes and news reactions rank below a decent story.

## The 2K bin

When Make clips picks a clip that should have 2K footage and none of your captures match it, the clip doesn't go out without it. It waits in the **2K bin** (left rail; the badge shows how many), grouped by matchup: "Ric Flair vs Sting, 2 clips". Each matchup says how much of the match to record and what to name the file.

Then either:
- press **Attach capture…** and pick the recording (a file from outside your 2K folder is copied in under the matchup's name, so future clips find it too), then **Render**; or
- just save the recording in your 2K folder under the name shown. The bin spots it, and the next Make clips renders those clips by itself.

Click a matchup's name to change who the match is between. **Render without 2K** skips the footage; **Remove** puts a clip back in Review. From Review, **Send to 2K bin** adds any clip. Interviews with clips in the bin are never cleaned up, so the video is there when you render. To go back to rendering face-only when nothing matches: Settings > 2K footage > **When no capture matches**.

## Extras

- **Caption proofreading** (on): before a clip renders, Claude checks its captions for misheard names and respells them. It can only swap a word for a word, so timing never changes.
- **Cold open** (off; Settings > Make clips): each clip starts with a two-second flash of its best moment, then plays from the top. Works on clips picked after you turn it on.
- **Learn from my views** (on): once about eight posted clips have view counts in Library, Claude sees your best and worst performers, and averages by length and speaker, when it picks new clips.
- **Cover frames**: in Review, open a finished clip, pause on the frame you want and press **Use this frame as the cover**. The image is saved next to the video for uploading as the cover.
- **Posting reminders** (off; Settings > Posting and files): a Windows notification when a scheduled clip's time arrives, whether or not the app is open.
- **Spent on Claude** (Settings > Claude): this month's and last month's API spend, by job.
- **Copy log for support** (Settings > Posting and files): copies the recent log and version details to paste when something breaks.

## Storage

Settings > **Storage** shows how much space interview videos and finished clips take, with two rules:

- **Delete interview videos** (default: a week after clips are made). Transcripts stay, and if you re-render one of its clips later, the video downloads again by itself.
- **Delete finished clips** (default: a month after posting). Clips you haven't posted are never deleted; posted clips keep their view counts in History.

Rules run when the app opens and after each Make clips; **Clean up now** runs them immediately. **Delete** on an interview in Home removes it with its download and transcript (finished clips stay in Library). Videos you added from your own folders are never deleted.

## The screens

- **Home**: the Make clips button with live steps (Find stories, Download, Transcribe, Pick clips, Render), found interviews, your interviews and this week's topics. **Log** in the bottom bar opens the full log.
- **Library**: **Delete** on a clip removes its video and takes it off the to-post list (it counts as a rejected pick, so it won't come back). Posted clips need **Undo** first, so their view history isn't lost by accident.
- **Review**: the source plays in the app. Drag the red handles in the transcript (or on the waveform) to move the start and end; the arrow keys move a focused handle one word. Clicking a word plays from there without changing the clip. Words light up as they're spoken. **Snap to words** tidies the edges. Captions, hashtags and layout save as you edit. **Render clip** makes the video; **Finished** shows it in a phone frame.
- **Library**: thumbnails of finished clips; hover to play. **Copy caption** copies caption and hashtags. **Schedule** assigns the next posting slot (set the same time in TikTok Studio). **Mark posted** moves it to history, where you can log views.
- **Settings**: everything adjustable, grouped by job. The moon/sun button at the bottom left switches light and dark; by default the app follows Windows.

Review shortcuts:

| Key | Does |
| --- | --- |
| Space | Play or pause (plays the selection, stops at the end) |
| I / O | Set the start / end at the playhead |
| J / L | Step back / forward half a second (hold Shift for a tenth) |

## What the clip looks like

Matched to your edits:

- 1080x1920. Your 2K match fills the top 47%; the interview, face-tracked and zoomed in, fills the bottom.
- Captions sit on the seam, three words at a time, current word in yellow, heavy italic, sized to match your CapCut exports (Poppins Black ships with the app; type Komika Axis in Settings if you install CapCut's font).
- The 2K match plays at one fixed speed (2x by default) and is timed so its finish and Winner screen land as the clip ends. Gameplay audio is always muted.
- On shots with two or more people (a two-shot, a split-screen podcast), the interview crop cuts to whoever is talking, the way an editor would. Brief interjections don't pull it away.
- Old 4:3 interviews uploaded with bars down the sides are cropped inside the real picture, so the bars never show.
- A name plate (speaker and source, like your HBK clip) slides in for the first few seconds.
- If a clip has no matching 2K capture, it falls back to a full-screen face-tracked crop with the same captions.
- Burned-in lower-third watermarks are kept out of the zoomed interview crop when the source preset knows about them.
- Hook text and context cards are available in Settings but off, since your edits don't use them.

Every video gets a matching `.txt` file with its caption and hashtags, handy if you upload from your phone.

## 2K footage

Point **Settings > 2K footage folder** at your captures. Name them after the matchup, or use a folder per wrestler:

```
2K\Ventura vs Hogan.mp4
2K\HBK vs Cornette.mp4
2K\Enzo Amore\vs Gotch NXT.mp4
```

Claude names the two people who should fight for each clip (usually the speaker and who they're talking about), and a capture with both of them beats one with only one. Nicknames work if they're in your name list (`Shawn Michaels = HBK`, `Rob Van Dam = RVD`), and so do last names like "Cornette."

**2K speed** is one setting for every capture, since you record at normal speed. The finish always lands on the clip's last frame:

- Match longer than the clip needs: it starts partway in.
- Match too short: other captures of the same matchup play first (name them alike, such as `Enzo vs Gotch 1.mp4` and `Enzo vs Gotch 2.mp4`).
- Only one short capture: it loops from the start.

At 2x, a 90-second clip uses 3 minutes of capture.

**Layout for Make clips**: **split when matched** (your current format, default), **alternate** (every other clip, so the Library header can compare average views with and without 2K), or **face only**.

In **Review** you can switch any clip's layout, pick a specific capture with **Choose…**, or press **Auto-match**.

**Finding the finish.** You don't need to trim captures. The first time a capture is used, Claude looks at frames from its last five minutes and finds the winner screen (or, in arenas that show no winner graphic, the victory celebration). The clip is timed to end there, and anything after it (replays, menus) is never shown. The answer is remembered per file. If nothing is found, or you're in Paste mode, the capture is used to its very end, so a trimmed capture still works. Switch it off with Settings > 2K footage > **Find the finish**.

## Costs

Pro plans don't include API credits, so API mode uses prepaid credit. Current Sonnet 5.5 rates:

| Step | Typical cost |
| --- | --- |
| Picking clips from 1 hour of interview | about $0.08 |
| News scout (web search) | about $0.25 to $0.50 per refresh |
| Ranking YouTube candidates | about $0.03 |
| Reading captions to find stories | under $0.01 per interview |
| Finding a 2K capture's finish | about $0.02, once per capture |
| Proofreading a clip's captions | well under $0.01 per clip |

At three posts a week that's roughly **$4 to $8 a month**, most of it the news scout. Changing **Check the news every** in Settings from 2 days to 4 roughly halves that part. Every call logs its cost. **Paste** mode (Settings) costs nothing: the app copies a packet you paste into your Claude Project and you paste the reply back. Paste mode can't search for interviews on its own, so you'd queue links yourself.

## Fixing transcript names

Whisper mishears wrestler names. Two text files fix most of it:

- **Name hints**: names sent to Whisper as spelling hints. Add anyone who keeps getting mangled.
- **Fixes**: `what it wrote => what it should say`. Applied to every transcript automatically.

Both are under Settings > Files & schedule.

## Sources

The scout favors interview and podcast channels (Chris Van Vliet, Inside the Ropes, Busted Open and others in **Edit Preferred channels**) and never pulls from official promotion channels (**Edit Blocked channels**), since match footage gets Content ID claims fast.

## If something goes wrong

- **Install fails mentioning onnxruntime or "ResolutionImpossible"**: the environment was built with a Python that's too new. The current launcher detects this, deletes the `.venv` folder and rebuilds it with 3.12; if it still fails, delete `.venv` yourself and relaunch.
- **"ffmpeg not found"** (source copies only; the installer includes it): run `winget install Gyan.FFmpeg` in a terminal, then relaunch.
- **Transcription is slow**: the CPU model takes roughly a third of the video's length. An NVIDIA GPU makes it several times faster; if the log says the GPU failed to load, it falls back to CPU automatically.
- **A clip starts or ends mid-word**: open it in Review, press Snap to words or drag the handles, then Render clip.
- **Wrong person in frame on a two-shot**: the crop follows whoever is talking, judged from mouth movement and the audio together. If it picks wrong on a clip, switch its Layout to Wide and render again; to turn it off everywhere, Settings > 2K footage > **Follow the speaker**.
- **Download fails**: YouTube changes often. Shoot Clipper fetches newer versions of its downloader (yt-dlp) by itself, once a day and again whenever a download fails, so most breaks fix themselves within a day or two. If the log shows “Sign in to confirm you're not a bot”, YouTube is limiting your connection; wait an hour.
- **A source won't play in Review** (some MKV or AVI files): press **Make a preview copy** on the player. Rendering works either way.
- Everything the app does is written to `%APPDATA%\ShootClipper\app.log` (Settings > Open app log). Scheduled runs also write `autopilot.log` in the same folder. Send both if something breaks.

## Updating

When a new version is out, **Update to …** appears in the bottom bar a few seconds after the app opens (or press **Check for updates** in Settings > Updates). Click it and Shoot Clipper downloads the new version, closes, installs it and reopens. Your settings, library, API key and text files live in `%APPDATA%\ShootClipper`, so updates never touch them. Uninstalling leaves them in place too.

## Moving from the zip version

Install as above. Your settings, library and API key carry over automatically. Then:

- If you turned on **Daily run**, press **Turn on** again in Settings so it points at the new app.
- Delete the old unzipped folder (including its `.venv`), or keep it if you like running from source.

## Running from source

Developers can still run from a copy of this repository: double-click `Launch Shoot Clipper.bat`, which sets up Python 3.12, the packages and ffmpeg. Updates for a source copy go through Settings > Updates > **Install update…** with a zip.

**Tests.** `pip install -r requirements-dev.txt`, then `python -m pytest tests`. The suite runs the real code against a fake Claude server, a fake Whisper and small ffmpeg-generated videos, so it needs no network, API key or model download.

**Releases.** Change the `VERSION` file on main (for example to `2026.11.16`). GitHub Actions runs the tests on Windows, builds the installer, runs the packaged app's self-test, and only then attaches it to a release; installed copies pick it up the next time they open. Pushing a branch named `ci/anything` does the same as a dry run without publishing.

**Dependencies.** `requirements.txt` gives the allowed ranges. `requirements.lock` is written by the release workflow and pins the exact versions that last passed, so a library can't break a release on its own. It is rebuilt only when `requirements.txt` changes. yt-dlp is deliberately left out and always current.
