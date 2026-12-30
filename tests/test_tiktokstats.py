"""Reading a TikTok Studio export and matching it to posted clips."""
import datetime as dt
import zipfile

import pytest

from clipper import analyze, db, tiktokstats
from clipper.api import Api

HEAD = ["Video title", "Video link", "Post time", "Total views", "Total likes", "Average watch time"]


def posted(*items):
    iid = db.add_interview("Shoot")
    out = []
    for title, caption, at in items:
        cid, = db.add_clips(iid, [{"title": title, "caption": caption, "hashtags": "#wwe #wrestling", "speaker": "Flair",
                                   "start": 0, "end": 70}])
        db.update_clip(cid, status="posted", posted_at=at, scheduled_at=at)
        out.append(cid)
    return out


def write_csv(path, rows, enc="utf-8-sig", sep=","):
    path.write_text("\r\n".join(sep.join(f'"{c}"' for c in r) for r in rows), encoding=enc)
    return path


def write_xlsx(path, rows):
    """Shared strings, numbers, a date as Excel stores it, and a gap, like a real workbook."""
    strings, body = [], ""
    for y, r in enumerate(rows, 1):
        cells = ""
        for x, v in enumerate(r):
            if v == "":
                continue
            ref = f"{chr(65 + x)}{y}"
            if isinstance(v, (int, float)):
                cells += f'<c r="{ref}"><v>{v}</v></c>'
            else:
                strings.append(v)
                cells += f'<c r="{ref}" t="s"><v>{len(strings) - 1}</v></c>'
        body += f'<row r="{y}">{cells}</row>'
    ns = 'xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"'
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("xl/workbook.xml", f"<workbook {ns}/>")
        z.writestr("xl/sharedStrings.xml", f"<sst {ns}>" + "".join(f"<si><r><t>{s}</t></r></si>" for s in strings) + "</sst>")
        z.writestr("xl/worksheets/sheet1.xml", f"<worksheet {ns}><sheetData>{body}</sheetData></worksheet>")
    return path


def test_csv_rows_find_their_clips(cfg, tmp_path):
    a, b, c = posted(("Herd story", "Jim Herd wanted Flair to shave his head and be Spartacus", "2026-12-21T19:30"),
                     ("Plane ride", "The plane ride nobody talks about", "2026-12-23T19:30"),
                     ("Unmatched", "Heenan on the weasel suit", "2026-12-25T19:30"))
    f = write_csv(tmp_path / "Content.csv", [
        HEAD,
        ["Jim Herd wanted Flair to shave his he...", "https://www.tiktok.com/@x/video/111", "2026-12-21 19:31", "12,345", "9", "31.5"],
        ["The plane ride nobody talks about #wwe #wrestling", "https://www.tiktok.com/@x/video/222", "12/23/2026", "1.2M", "9", "0:12"],
        ["An old CapCut edit", "https://www.tiktok.com/@x/video/333", "2025-01-01", "50", "1", "3"]])
    got = tiktokstats.match(tiktokstats.read(f))
    assert [(m["id"], m["views"], m["avg_watch"], m["sure"]) for m in got["matches"]] == [(b, 1_200_000, 12, True), (a, 12345, 31.5, True)]
    assert got["others"] == ["An old CapCut edit"] and got["missing"] == ["Unmatched"]
    assert db.get_clip(a)["views"] == 0                     # nothing is saved until you say so
    assert tiktokstats.save(got["matches"]) == 2 and db.get_clip(a)["views"] == 12345
    # Next time the link settles it, even with the caption changed, and views never go down.
    again = [{"title": "different words", "link": "https://tiktok.com/@x/video/111?lang=en", "time": None, "views": 90, "avg_watch": 0}]
    m = tiktokstats.match(again)["matches"]
    assert [x["id"] for x in m] == [a]
    tiktokstats.save(m)
    assert db.get_clip(a)["views"] == 12345 and db.get_clip(a)["avg_watch"] == 31.5
    assert c


def test_two_parts_with_nearly_the_same_caption(cfg):
    a, b = posted(("x (Part 1)", "Part 1: the night Piper got stabbed", "2026-12-21T19:30"),
                  ("x (Part 2)", "Part 2: the night Piper got stabbed", "2026-12-23T19:30"))
    for times in ((dt.datetime(2026, 12, 21, 19, 30), dt.datetime(2026, 12, 23, 19, 30)), (None, None)):
        rows = [{"title": t, "link": "", "time": at, "views": v, "avg_watch": 0} for t, v, at in
                (("Part 2: the night Piper got stabbed #wwe", 2, times[1]), ("Part 1: the night Piper got stabbed #wwe", 1, times[0]))]
        assert {m["id"]: m["views"] for m in tiktokstats.match(rows)["matches"]} == {a: 1, b: 2}


def test_excel_with_notes_above_the_headings(cfg, tmp_path):
    a, = posted(("Herd story", "Jim Herd wanted Flair to shave his head", "2026-12-21T19:30"))
    f = write_xlsx(tmp_path / "Content.xlsx", [["Exported from TikTok"], HEAD,
                                               ["Jim Herd wanted Flair to shave his head", "", 46377.8125, 987, 3, 22]])
    row, = tiktokstats.read(f)
    assert row["time"] == dt.datetime(2026, 12, 21, 19, 30) and row["views"] == 987
    assert tiktokstats.match([row])["matches"][0]["id"] == a


@pytest.mark.parametrize("enc, sep", [("utf-16", "\t"), ("cp1252", ";")])
def test_other_encodings(tmp_path, enc, sep):
    f = write_csv(tmp_path / "a.csv", [HEAD, ["Café “story”", "", "2026/12/21", "1.234", "", ""]], enc, sep)
    assert tiktokstats.read(f)[0]["views"] == 1234 and tiktokstats.read(f)[0]["title"].startswith("Café")


def test_files_that_cant_help_say_why(tmp_path):
    daily = write_csv(tmp_path / "Overview.csv", [["Date", "Video Views", "Profile Views", "Likes"], ["2026-12-21", "500", "3", "9"]])
    with pytest.raises(tiktokstats.NotPerVideo, match="daily totals"):
        tiktokstats.read(daily)
    with pytest.raises(ValueError, match="Couldn't find"):
        tiktokstats.read(write_csv(tmp_path / "x.csv", [["a", "b"], ["1", "2"]]))
    # A zip with both kinds uses the one with videos.
    with zipfile.ZipFile(tmp_path / "all.zip", "w") as z:
        z.write(daily, "Overview.csv")
        z.write(write_csv(tmp_path / "c.csv", [HEAD, ["Story", "", "", "77", "", ""]]), "Content.csv")
    assert tiktokstats.read(tmp_path / "all.zip")[0]["views"] == 77


def test_through_the_app(cfg, tmp_path, monkeypatch):
    a, = posted(("Herd story", "Jim Herd wanted Flair to shave his head", "2026-12-21T19:30"))
    f = write_csv(tmp_path / "Content.csv", [HEAD, ["Jim Herd wanted Flair to shave his head", "", "2026-12-21", "500", "1", "20"]])
    api = Api()
    monkeypatch.setattr(api, "_dialog", lambda *a, **k: [str(f)])
    d = api.stats_open()["data"]
    assert d["file"] == "Content.csv" and api.stats_save(d["matches"])["data"] == 1
    assert db.get_clip(a)["views"] == 500
    assert "watched 20s of it on average" in analyze.performance_notes(min_clips=1)
