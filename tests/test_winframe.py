"""The app's own title bar: what the page asks for and what Windows is told.
The real thing, with a real mouse, is checked on Windows by clipper/rehearsal.py."""
import urllib.request

import pytest

from clipper import server, winframe
from clipper.api import Api


class User32:
    def __init__(self, zoomed=False, held=True, swapped=False):
        self.zoomed, self.held, self.swapped, self.sent = zoomed, held, swapped, []

    def GetSystemMetrics(self, n):
        return int(self.swapped)

    def GetAsyncKeyState(self, key):
        return -32768 if self.held and key == (2 if self.swapped else 1) else 0

    def IsZoomed(self, hwnd):
        return self.zoomed

    def PostMessageW(self, *a):
        self.sent.append(a)


@pytest.mark.parametrize("what, user, sent", [
    ("minimize", {}, (9, 0x112, 0xF020, 0)),
    ("maximize", {}, (9, 0x112, 0xF030, 0)),
    ("maximize", {"zoomed": True}, (9, 0x112, 0xF120, 0)),
    ("close", {}, (9, 0x10, 0, 0)),
    ("top", {}, (9, winframe.WM_GRAB, 12, 0)),
    ("move", {"swapped": True}, (9, winframe.WM_GRAB, 2, 0)),
    ("move", {"held": False}, None),            # already let go: don't glue the window to the pointer
])
def test_buttons_and_edges(monkeypatch, what, user, sent):
    u = User32(**user)
    monkeypatch.setattr(winframe, "_load", lambda: (u, None, None))
    api = Api()
    assert api.window_action(what) == {"data": None} and u.sent == []      # no window of ours yet
    api._hwnd = 9
    assert api.window_action(what) == {"data": None}
    assert u.sent == ([sent] if sent else [])
    assert api.window_state()["data"]["maximized"] is u.zoomed
    assert "error" in api.window_action("explode")


def test_page_shows_the_bar_only_when_the_window_gave_up_its_own():
    api = Api()
    _, port = server.start(api, 0)

    def page():
        return urllib.request.urlopen(f"http://127.0.0.1:{port}/").read().decode()
    assert 'data-frame=""' in page()
    api._frame = "native"
    assert 'data-frame="native"' in page()
