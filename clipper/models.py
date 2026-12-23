"""Which Claude model to use.

Settings hold either an exact model or "auto-sonnet" / "auto-opus" / "auto-haiku", meaning the
newest one of that kind. Once a day the app asks the API which models the key can use, so a new
release is picked up without an app update.

Two guards: only versions with the same first number as the ones this build knows (5.x) are
picked up on their own, because a bigger jump can change the price or how requests work; and if
a new model turns a request down, that request is redone on the previous one and the new model is
left alone until the next app update.
"""
import re
import threading
import time

from . import config, util

NEWEST = {"sonnet": "claude-sonnet-5-6", "opus": "claude-opus-5-6", "haiku": "claude-haiku-5-5"}
CHECK_EVERY = 86400
_ID = re.compile(r"^claude-(sonnet|opus|haiku)-(\d+)-(\d+)$")
_lock = threading.Lock()
_chosen = set()          # models picked automatically (only these get a fallback)


def _path():
    return config.APP_DIR / "models.json"


def _state():
    s = util.read_json(_path(), {})
    s = s if isinstance(s, dict) else {}
    # Models turned down under an older app version get another chance after an update.
    if s.get("built_for") != NEWEST:
        s["rejected"] = []
    return s


def _save(s):
    try:
        util.write_json(_path(), dict(s, built_for=NEWEST), indent=1)
    except OSError:
        pass


def parse(model):
    """("sonnet", (5, 6)) or None."""
    m = _ID.match(model or "")
    return (m.group(1), (int(m.group(2)), int(m.group(3)))) if m else None


def name(model):
    p = parse(model)
    return f"{p[0].title()} {p[1][0]}.{p[1][1]}" if p else model


def newest(family):
    base = NEWEST[family]
    s = _state()
    rejected = set(s.get("rejected") or [])
    major = parse(base)[1][0]
    options = [m for m in list(s.get("available") or []) + [base]
               if parse(m) and parse(m)[0] == family and parse(m)[1][0] == major and m not in rejected]
    if options:
        return max(options, key=lambda m: parse(m)[1])
    return previous(base) or base


def previous(model):
    """The next older version of this model that the app has a price for, or ""."""
    p = parse(model)
    if not p:
        return ""
    older = [m for m in config.MODEL_PRICES if parse(m) and parse(m)[0] == p[0] and parse(m)[1] < p[1]]
    return max(older, key=lambda m: parse(m)[1]) if older else ""


def resolve(value):
    """An exact model for a setting's value."""
    if (value or "").startswith("auto-"):
        m = newest(value[5:] if value[5:] in NEWEST else "sonnet")
        _chosen.add(m)
        return m
    return value


def main(cfg):
    return resolve(cfg.get("model") or "auto-sonnet")


def small(cfg):
    return resolve(cfg.get("screen_model") or "auto-haiku")


def price(model):
    """(input, output) dollars per million tokens. A model newer than this build is priced like
    the newest one of its kind that the build knows."""
    if model in config.MODEL_PRICES:
        return config.MODEL_PRICES[model]
    p = parse(model)
    return config.MODEL_PRICES[NEWEST[p[0]]] if p else (2.0, 10.0)


def reject(model):
    """Stop picking this model automatically. Returns the one to use instead, or ""."""
    if model not in _chosen:
        return ""
    with _lock:
        s = _state()
        s["rejected"] = sorted(set(s.get("rejected") or []) | {model})
        _save(s)
    family = parse(model)[0]
    use = newest(family)
    use = use if use != model else previous(model)
    if use:
        _chosen.add(use)
    return use


def refresh(cfg, log=None, force=False):
    """Ask the API which models this key can use (once a day)."""
    if cfg.get("analysis_mode") != "api" or not config.get_api_key():
        return False
    s = _state()
    if not force and time.time() - (s.get("checked") or 0) < CHECK_EVERY:
        return False
    try:
        from . import llm
        listed = [m.id for m in llm.client().models.list(limit=100)]
    except Exception:
        return False                     # offline or a restricted key: keep using what's known
    with _lock:
        before = {f: newest(f) for f in NEWEST}
        s = _state()
        s["available"] = sorted(m for m in listed if parse(m))
        s["checked"] = time.time()
        _save(s)
        for f in ("sonnet", "opus", "haiku"):
            now = newest(f)
            used = f"auto-{f}" in (cfg.get("model"), cfg.get("screen_model"))
            if log and used and now != before[f]:
                log(f"Claude {name(now)} is out, so the app will use it from now on (was {name(before[f])}).")
    return True


def options():
    """[[value, label], ...] for the Settings menu."""
    out = [["auto-sonnet", f"Newest Sonnet (now {name(newest('sonnet')).split()[-1]})"],
           ["auto-opus", f"Newest Opus (now {name(newest('opus')).split()[-1]})"]]
    return out + [[m, name(m) + " only"] for m in config.MODEL_PRICES if parse(m)[0] != "haiku"]
