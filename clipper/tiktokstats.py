"""View counts from a TikTok Studio export, matched to the clips you've posted.

TikTok changes this file now and then, and there's more than one kind, so nothing here relies on
column order or exact headings: it looks for a row of headings with a views column and something
that says which video each row is. A file with only daily totals is recognized and turned down.
Reads .csv and .xlsx (and a .zip of them) with the standard library.
"""
import csv
import datetime as dt
import difflib
import io
import re
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

from . import db, posting, render

COLUMNS = {
    "views": ("total views", "video views", "views", "view count", "total video views", "plays", "play count", "video view"),
    "title": ("video title", "title", "caption", "video description", "description", "post title", "post caption",
              "video caption", "content", "post", "video", "video name"),
    "link": ("video link", "link", "url", "video url", "post link", "post url", "permalink"),
    "time": ("post time", "posted time", "publish time", "date posted", "posted", "posted on", "post date", "publish date",
             "create time", "created", "created on", "date published", "video publish time", "upload time", "time"),
    "avg_watch": ("average watch time", "avg watch time", "average time watched", "avg. watch time", "average watch time s",
                  "average watch time seconds"),
    "day": ("date", "day"),
}
MAX_BYTES = 60_000_000


class NotPerVideo(ValueError):
    pass


# ── reading the file ────────────────────────────────────────────────────────

def _csv_rows(blob):
    for enc in ("utf-8-sig", "utf-16", "cp1252"):
        if enc == "utf-16" and blob[:2] not in (b"\xff\xfe", b"\xfe\xff"):
            continue
        try:
            text = blob.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    else:
        text = blob.decode("latin-1")
    head = "\n".join(text.splitlines()[:10])
    sep = max(",;\t", key=head.count)
    return [[c.strip() for c in r] for r in csv.reader(io.StringIO(text, newline=""), delimiter=sep)]


def _xlsx_sheets(z):
    ns = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}

    def text(el):
        return "".join(t.text or "" for t in el.iter(f"{{{ns['m']}}}t"))
    shared = []
    if "xl/sharedStrings.xml" in z.namelist():
        shared = [text(si) for si in ET.fromstring(z.read("xl/sharedStrings.xml")).findall("m:si", ns)]
    for name in sorted(n for n in z.namelist() if re.fullmatch(r"xl/worksheets/[^/]+\.xml", n)):
        rows = []
        for row in ET.fromstring(z.read(name)).iter(f"{{{ns['m']}}}row"):
            cells = []
            for i, c in enumerate(row.findall("m:c", ns)):
                letters = re.match(r"[A-Z]+", c.get("r") or "")
                at = i
                if letters:
                    at = 0
                    for ch in letters.group():
                        at = at * 26 + ord(ch) - 64
                    at -= 1
                v, kind = c.find("m:v", ns), c.get("t")
                value = text(c) if kind == "inlineStr" else (v.text or "") if v is not None else ""
                if kind == "s" and value:
                    value = shared[int(value)]
                cells += [""] * (at - len(cells))
                cells.append(value.strip())
            rows.append(cells)
        yield rows


def tables(path):
    """Every table in the file as lists of text cells."""
    path = Path(path)
    blob = path.read_bytes()
    if not zipfile.is_zipfile(io.BytesIO(blob)):
        if blob[:4] == b"\xd0\xcf\x11\xe0":
            raise ValueError("That's an old-style Excel file. Open it in Excel, save it as .xlsx or .csv, and pick that.")
        return [_csv_rows(blob)]
    out = []
    with zipfile.ZipFile(io.BytesIO(blob)) as z:
        if sum(i.file_size for i in z.infolist()) > MAX_BYTES:
            raise ValueError("That file is far bigger than a TikTok stats export.")
        if "xl/workbook.xml" in z.namelist():
            return list(_xlsx_sheets(z))
        for n in z.namelist():
            if n.lower().endswith(".csv"):
                out.append(_csv_rows(z.read(n)))
            elif n.lower().endswith(".xlsx"):
                with zipfile.ZipFile(io.BytesIO(z.read(n))) as inner:
                    if sum(i.file_size for i in inner.infolist()) <= MAX_BYTES:
                        out += list(_xlsx_sheets(inner))
    return out


# ── making sense of it ──────────────────────────────────────────────────────

def _head(cell):
    return re.sub(r"[^a-z.]+", " ", str(cell).lower()).strip()


def _columns(row):
    """{field: column index} if this looks like the row of headings."""
    heads = [_head(c) for c in row]
    found = {}
    for field, names in COLUMNS.items():
        for n in names:                                  # listed best first
            if n in heads and heads.index(n) not in found.values():
                found[field] = heads.index(n)
                break
    return found


def number(text):
    """"12,345", "12.3K" and "1.2M" as whole numbers; None for anything else."""
    m = re.fullmatch(r"\s*([\d.,\s]*\d)\s*([kmb]?)\s*", str(text), re.I)
    if not m:
        return None
    digits, unit = re.sub(r"\s", "", m.group(1)), m.group(2).lower()
    if unit:
        return round(float(digits.replace(",", ".")) * {"k": 1e3, "m": 1e6, "b": 1e9}[unit])
    if re.fullmatch(r"\d{1,3}([.,]\d{3})+", digits):      # thousands separators, either style
        return int(re.sub(r"[.,]", "", digits))
    try:
        return round(float(digits.replace(",", "")))
    except ValueError:
        return None


def seconds(text):
    """"12.4", "12.4s" or "0:12" as seconds, or 0."""
    t = str(text).strip().lower().rstrip("s").strip()
    if re.fullmatch(r"\d+:\d{2}(:\d{2})?", t):
        out = 0
        for p in t.split(":"):
            out = out * 60 + int(p)
        return float(out)
    try:
        return float(t)
    except ValueError:
        return 0.0


def when(text, now=None):
    """The row's date, as well as it can be read, or None."""
    t = str(text).strip()
    if re.fullmatch(r"\d{5}(\.\d+)?", t):                 # Excel's day number
        return dt.datetime(1899, 12, 30) + dt.timedelta(days=float(t))
    t = re.sub(r"\s*(utc|gmt|z)?\s*([+-]\d\d:?\d\d)?$", "", t, flags=re.I) if ":" in t else t
    try:
        return dt.datetime.fromisoformat(t).replace(tzinfo=None)
    except ValueError:
        pass
    now = now or dt.datetime.now()
    for f in ("%Y/%m/%d %H:%M:%S", "%Y/%m/%d %H:%M", "%Y/%m/%d", "%m/%d/%Y %H:%M:%S", "%m/%d/%Y %H:%M", "%m/%d/%Y %I:%M %p",
              "%m/%d/%Y", "%b %d, %Y, %I:%M %p", "%b %d, %Y %I:%M %p", "%b %d, %Y", "%B %d, %Y", "%d %b %Y"):
        try:
            return dt.datetime.strptime(t, f)
        except ValueError:
            continue
    for f in ("%b %d, %I:%M %p", "%b %d", "%B %d"):       # no year: the most recent one
        try:
            d = dt.datetime.strptime(f"{now.year} {t}", f"%Y {f}")
            return d if d <= now + dt.timedelta(days=1) else d.replace(year=now.year - 1)
        except ValueError:
            continue
    return None


def read(path):
    """The videos in an export: [{"title", "link", "time", "views", "avg_watch"}]."""
    daily = False
    for rows in tables(path):
        for i, row in enumerate(rows[:25]):
            cols = _columns(row)
            if "views" not in cols:
                continue
            if "title" not in cols and "link" not in cols:
                daily = daily or "day" in cols
                continue
            out = []
            for r in rows[i + 1:]:
                def cell(field):
                    return r[cols[field]] if field in cols and cols[field] < len(r) else ""
                n = number(cell("views"))
                if n is None or not (cell("title") or cell("link")):
                    continue
                link = cell("link") if "tiktok.com" in cell("link") else ""
                out.append({"title": cell("title"), "link": link, "time": when(cell("time")) or when(cell("day")),
                            "views": n, "avg_watch": seconds(cell("avg_watch"))})
            if out:
                return out
    if daily:
        raise NotPerVideo("This file only has your account's daily totals, not a row for each video. In TikTok Studio, "
                          "look for a download on the page that lists your videos (Analytics > Content, or Posts).")
    raise ValueError("Couldn't find a list of videos with view counts in that file.")


# ── matching rows to clips ──────────────────────────────────────────────────

def _words(s):
    return re.sub(r"[^\w#]+", " ", str(s).lower()).strip()


def _video_id(link):
    m = re.search(r"/video/(\d+)", link or "")
    return m.group(1) if m else (link or "")


def score(row, clip):
    """How surely this row is this clip, 0 to 1."""
    if row["link"] and clip.get("tiktok_url"):
        return 1.0 if _video_id(row["link"]) == _video_id(clip["tiktok_url"]) else 0.0
    said = _words(re.sub(r"(…|\.\.\.)\s*$", "", row["title"]))
    text = 0.0
    if said:
        for whole in (_words(render.post_text(clip)), _words(clip.get("caption")), _words(clip["title"])):
            if not whole:
                continue
            if len(said) >= 12 and whole.startswith(said):
                text = max(text, 1.0)
            n = min(len(said), len(whole))
            if n >= 8:
                text = max(text, difflib.SequenceMatcher(None, said[:n], whole[:n]).ratio())
    at = posting._when(clip) or _posted(clip)
    gap = abs((row["time"] - at).total_seconds()) / 3600 if row["time"] and at else None
    near = gap is not None and gap <= 36                    # a day's leeway for time zones and date-only rows
    if text >= 0.85:
        # The same words twice (a repost, or two parts) are told apart by when they went out.
        return (0.9 if gap is None else 0.95 - gap / 720 if near else 0.7) + text * 0.04
    if text >= 0.6 and near:
        return 0.65
    return 0.0


def _posted(clip):
    try:
        return dt.datetime.fromisoformat(clip.get("posted_at") or "")
    except ValueError:
        return None


def match(rows, clips=None):
    """{"matches": [...], "others": [titles], "missing": [clip titles]}. Each clip gets one row at most."""
    if clips is None:
        clips = db.list_clips(statuses=["posted"])
    pairs = sorted(((score(r, c), i, c["id"]) for i, r in enumerate(rows) for c in clips), key=lambda p: -p[0])
    by_id, row_used, clip_used, matches = {c["id"]: c for c in clips}, set(), set(), []
    for s, i, cid in pairs:
        if s < 0.6 or i in row_used or cid in clip_used:
            continue
        row_used.add(i)
        clip_used.add(cid)
        r, c = rows[i], by_id[cid]
        matches.append({"id": cid, "title": c["title"], "row_title": r["title"], "views": r["views"], "was": c["views"] or 0,
                        "avg_watch": r["avg_watch"], "link": r["link"], "sure": s >= 0.85,
                        "posted": (c.get("posted_at") or "")[:10]})
    matches.sort(key=lambda m: -m["views"])
    return {"matches": matches, "others": [r["title"] or r["link"] for i, r in enumerate(rows) if i not in row_used],
            "missing": [c["title"] for c in clips if c["id"] not in clip_used], "rows": len(rows)}


def save(matches):
    """Store the ticked rows. Views only go up: an export can cover just a few days."""
    n = 0
    for m in matches:
        c = db.get_clip(int(m["id"]))
        if not c or c["status"] != "posted":
            continue
        fields = {"views": max(int(m["views"]), c["views"] or 0)}
        if float(m.get("avg_watch") or 0) > 0:
            fields["avg_watch"] = float(m["avg_watch"])
        if m.get("link"):
            fields["tiktok_url"] = str(m["link"])[:300]
        db.update_clip(c["id"], **fields)
        n += 1
    return n
