"""Settings, editable data files, and API key storage.

User data lives in %APPDATA%\\ShootClipper (Windows) so updating the app
never wipes the name list, fixes, presets or database.
"""
import json
import os
import shutil
from pathlib import Path

APP_NAME = "ShootClipper"
BUNDLED_DATA = Path(__file__).resolve().parent.parent / "data"

if os.name == "nt":
    APP_DIR = Path(os.environ.get("APPDATA", Path.home())) / APP_NAME
else:
    APP_DIR = Path.home() / ".shootclipper"

CONFIG_PATH = APP_DIR / "config.json"
NAMES_PATH = APP_DIR / "names.txt"
FIXES_PATH = APP_DIR / "fixes.txt"
SOURCES_PATH = APP_DIR / "sources.json"
DB_PATH = APP_DIR / "library.db"

DEFAULTS = {
    "workspace": str(Path.home() / "ShootClipper"),
    "analysis_mode": "api",            # "api" or "paste"
    "model": "auto-sonnet",           # auto-sonnet | auto-opus (newest of that kind) or an exact model
    "whisper_model": "auto",           # auto | small | medium | large-v3-turbo | base
    "device": "auto",                  # auto | cpu | cuda
    "handle": "",                      # e.g. @yourchannel, printed in the watermark bar
    "mask_swears": True,               # f**k style masking in burned-in captions
    "context_cards": False,            # your edits don't use them; on = setup card before the clip
    "post_days": [0, 2, 4],            # Mon, Wed, Fri
    "post_time": "19:30",
    "caption_color": "&H00FFFFFF",     # ASS BGR: white
    "highlight_color": "&H0000F2FF",   # ASS BGR: bright yellow, like your CapCut captions
    "font": "Poppins Black",           # bundled; Komika Axis is closer if you install it
    "font_italic": True,
    "caption_size": 116,               # measured against your exports (capitals ~50px tall)
    "caption_style": "seam",           # seam = 3 words on the split line, current word yellow; single = one big word
    "hook_text": False,
    "name_plate": True,                # lower-third with speaker + source, like your HBK clip
    "interview_zoom": 1.35,            # how tight the interview panel is in split layout
    "news_refresh_days": 2,          # how often the scout re-searches the news
    "auto_clips": 2,                 # clips Autopilot renders per interview
    "auto_min_rating": 4,
    "open_folder_when_done": False,
    "proofread_captions": True,      # Claude checks each clip's captions against your name list before rendering
    "youtube_signin": "",            # "" off | firefox | chrome | edge | brave | file (cookies.txt)
    "youtube_cookies_file": "",
    "video_encoder": "auto",         # auto = graphics card when it works, cpu = always x264
    "minute_rule": True,             # every clip over a minute (TikTok Creator Rewards only pays on 1:00+)
    "cold_open": False,              # start each clip with a two-second flash of its best moment
    "learn_from_views": True,        # tell Claude which of your posted clips did well and badly
    "posting_reminders": False,      # Windows notification when a scheduled clip's slot arrives
    "gameplay_dir": "",              # folder of your own 2K captures
    "gameplay_speed": 2.0,           # fixed speed-up applied to every 2K capture
    "theme": "system",               # system | light | dark
    "config_version": 4,
    "framing_mode": "split when matched",  # split when matched | alternate (A/B test) | face only
    "transcribe_mode": "stories",    # stories = find the story sections from YouTube captions first and
                                     # transcribe only those; full = always transcribe everything
    "screen_model": "auto-haiku",  # small model that reads captions to find the stories
    "find_match_end": True,          # find each 2K capture's winner screen instead of using the end of the file
    "speaker_tracking": True,        # on shots with several people, crop to whoever is talking
    "part_matches": "one",             # two-part clips: one 2K match across both, or "each" gets its own
    "no_2k_match": "bin",              # bin = wait in the 2K bin for a capture; face = render without 2K
    "old_school_share": "half",        # third | half | most: share of found interviews that are old shoots
    "pick_mode": "ask",              # ask = Make clips shows found interviews to choose from; auto = picks
    "cleanup_downloads_days": 7,     # delete downloaded interview videos this long after clips are made (0 = never)
    "cleanup_clips_days": 30,        # delete finished clip videos this long after rendering (0 = never)
}

# Prices per million tokens (input, output), from Anthropic's pricing page, Dec 2026.
MODEL_PRICES = {
    "claude-sonnet-5-6": (2.00, 10.00),
    "claude-opus-5-6": (4.00, 20.00),
    "claude-sonnet-5-5": (2.00, 10.00),
    "claude-opus-5-5": (4.00, 20.00),
    "claude-haiku-5-5": (0.10, 0.50),
}

KEYRING_SERVICE = "ShootClipper"


BLOCKLIST_VERSION = 2
# Channels dropped from the preferred list when they joined the blocked list.
NO_LONGER_PREFERRED = {"talk is jericho", "grilling jr", "steve austin's broken skull sessions"}


def ensure_app_dir():
    APP_DIR.mkdir(parents=True, exist_ok=True)
    for name in ("names.txt", "fixes.txt", "sources.json", "channels.txt", "blocked_channels.txt",
                 "old_school.txt"):
        dst = APP_DIR / name
        if not dst.exists() and (BUNDLED_DATA / name).exists():
            shutil.copy(BUNDLED_DATA / name, dst)
    _update_lists()


def _update_lists():
    """Bring the user's copies of the bundled lists up to date once per list version,
    without undoing their own edits."""
    stamp = APP_DIR / ".lists_version"
    try:
        have = int(stamp.read_text().strip()) if stamp.exists() else 1
    except ValueError:
        have = 1
    if have >= BLOCKLIST_VERSION:
        return
    from . import blocklist
    try:
        blocked = APP_DIR / "blocked_channels.txt"
        bundled = (BUNDLED_DATA / "blocked_channels.txt").read_text(encoding="utf-8")
        mine = blocked.read_text(encoding="utf-8") if blocked.exists() else ""
        blocked.write_text(blocklist.merge_bundled(mine, bundled, BLOCKLIST_VERSION), encoding="utf-8")
        preferred = APP_DIR / "channels.txt"
        if preferred.exists():
            lines = preferred.read_text(encoding="utf-8").splitlines()
            keep = [l for l in lines if l.strip().lower() not in NO_LONGER_PREFERRED]
            preferred.write_text("\n".join(keep) + "\n", encoding="utf-8")
        stamp.write_text(str(BLOCKLIST_VERSION))
    except OSError:
        pass


def load():
    ensure_app_dir()
    cfg = dict(DEFAULTS)
    saved = {}
    if CONFIG_PATH.exists():
        try:
            saved = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
        except Exception:
            saved = {}
    cfg.update(saved)
    if saved and saved.get("config_version", 1) < 2:
        # Early builds saved caption_size 66, which rendered captions at about half the intended size.
        if saved.get("caption_size") == 66:
            cfg["caption_size"] = DEFAULTS["caption_size"]
        cfg["config_version"] = 2
    if saved and saved.get("config_version", 1) < 3:
        cfg["open_folder_when_done"] = False      # the folder no longer opens by itself
        cfg["config_version"] = 3
    if saved and saved.get("config_version", 1) < 4:
        # Settings used to hold an exact model; now they follow the newest of the same kind.
        cfg["model"] = {"claude-sonnet-5-5": "auto-sonnet", "claude-opus-5-5": "auto-opus"}.get(
            cfg["model"], cfg["model"])
        if cfg["screen_model"] == "claude-haiku-5-5":
            cfg["screen_model"] = "auto-haiku"
        cfg["config_version"] = 4
    Path(cfg["workspace"]).mkdir(parents=True, exist_ok=True)
    return cfg


def save(cfg):
    ensure_app_dir()
    tmp = CONFIG_PATH.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(cfg, indent=2), encoding="utf-8")
    os.replace(tmp, CONFIG_PATH)       # never leaves a half-written settings file


# ── API key: Windows Credential Manager via keyring, file fallback ──────────

def get_api_key():
    try:
        import keyring
        k = keyring.get_password(KEYRING_SERVICE, "anthropic")
        if k:
            return k
    except Exception:
        pass
    p = APP_DIR / ".apikey"
    return p.read_text().strip() if p.exists() else os.environ.get("ANTHROPIC_API_KEY", "")


def set_api_key(key):
    key = key.strip()
    try:
        import keyring
        keyring.set_password(KEYRING_SERVICE, "anthropic", key)
        return "Saved to Windows Credential Manager"
    except Exception:
        (APP_DIR / ".apikey").write_text(key)
        return "Saved to app folder (keyring unavailable)"


# ── Editable data files ─────────────────────────────────────────────────────

def _name_lines():
    ensure_app_dir()
    if not NAMES_PATH.exists():
        return []
    return [l.strip() for l in NAMES_PATH.read_text(encoding="utf-8").splitlines()
            if l.strip() and not l.strip().startswith("#")]


def load_names():
    """Canonical names (left of '=' when a line lists nicknames)."""
    return [l.split("=", 1)[0].strip() for l in _name_lines()]


def load_aliases():
    """{'Shawn Michaels': ['HBK', 'Heartbreak Kid'], ...} from lines like 'Shawn Michaels = HBK, Heartbreak Kid'."""
    out = {}
    for l in _name_lines():
        if "=" in l:
            name, rest = l.split("=", 1)
            out[name.strip()] = [a.strip() for a in rest.split(",") if a.strip()]
    return out


def load_fixes():
    """Lines of 'wrong => right'. Returns list of (wrong, right)."""
    ensure_app_dir()
    if not FIXES_PATH.exists():
        return []
    out = []
    for line in FIXES_PATH.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=>" not in line:
            continue
        wrong, right = [x.strip() for x in line.split("=>", 1)]
        if wrong and right:
            out.append((wrong, right))
    return out


def load_sources():
    ensure_app_dir()
    if not SOURCES_PATH.exists():
        return {"None": {"bar": "none", "height": 0, "risk": "unknown"}}
    return json.loads(SOURCES_PATH.read_text(encoding="utf-8"))
