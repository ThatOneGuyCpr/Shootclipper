"""ShootClipper's own title bar on Windows.

The window stays an ordinary Windows window (so edge resizing, snapping, the shadow, the
taskbar and Alt+F4 all work as usual); only the strip Windows would draw the caption in is
handed to the page, which draws the bar from web/index.html instead.

  - WM_NCCALCSIZE gives the caption's height to the client area.
  - WebView2 treats elements styled `app-region: drag` as a real caption: dragging, snapping,
    double-click to maximize and the right-click window menu come from Windows itself.
  - The page covers the top edge, so it asks for a top-edge resize through `action`.

If any of this fails, api._frame stays "" and the page hides its bar: you get the standard one.
"""
import ctypes
import functools
import sys

from . import applog

WM_CLOSE, WM_NCCALCSIZE, WM_NCDESTROY = 0x0010, 0x0083, 0x0082
WM_SIZE, WM_WINDOWPOSCHANGING, WM_WINDOWPOSCHANGED = 0x0005, 0x0046, 0x0047
WM_NCLBUTTONDOWN, WM_SYSCOMMAND, WM_GRAB = 0x00A1, 0x0112, 0x8000 + 77
SC_MINIMIZE, SC_MAXIMIZE, SC_RESTORE = 0xF020, 0xF030, 0xF120
GRAB = {"move": 2, "top": 12, "topleft": 13, "topright": 14}       # HTCAPTION, HTTOP, ...
WS_CAPTION = 0x00C00000

_keep = {}          # hwnd -> the callback Windows holds a pointer to


class RECT(ctypes.Structure):
    _fields_ = [(n, ctypes.c_long) for n in ("left", "top", "right", "bottom")]


class POINT(ctypes.Structure):
    _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]


class MONITORINFO(ctypes.Structure):
    _fields_ = [("cbSize", ctypes.c_ulong), ("rcMonitor", RECT), ("rcWork", RECT), ("dwFlags", ctypes.c_ulong)]


class APPBARDATA(ctypes.Structure):
    _fields_ = [("cbSize", ctypes.c_ulong), ("hWnd", ctypes.c_void_p), ("uCallbackMessage", ctypes.c_uint),
                ("uEdge", ctypes.c_uint), ("rc", RECT), ("lParam", ctypes.c_ssize_t)]


@functools.lru_cache(maxsize=1)
def _load():
    """Our own handles to the Windows DLLs, so the signatures below can't upset pywebview's."""
    h, i, u, p = ctypes.c_void_p, ctypes.c_int, ctypes.c_uint, ctypes.c_ssize_t
    user, com, shell = (ctypes.WinDLL(n) for n in ("user32", "comctl32", "shell32"))
    for fn, res, args in (
            (user.GetWindowLongW, ctypes.c_long, (h, i)), (user.IsZoomed, i, (h,)), (user.IsIconic, i, (h,)),
            (user.GetDpiForWindow, u, (h,)), (user.GetSystemMetricsForDpi, i, (i, u)),
            (user.SetWindowPos, i, (h, h, i, i, i, i, u)), (user.PostMessageW, i, (h, u, ctypes.c_size_t, p)),
            (user.GetAsyncKeyState, ctypes.c_short, (i,)), (user.GetCursorPos, i, (ctypes.POINTER(POINT),)),
            (user.MonitorFromWindow, h, (h, ctypes.c_ulong)), (user.GetMonitorInfoW, i, (h, ctypes.POINTER(MONITORINFO))),
            (shell.SHAppBarMessage, ctypes.c_size_t, (ctypes.c_ulong, ctypes.POINTER(APPBARDATA))),
            (com.DefSubclassProc, p, (h, u, ctypes.c_size_t, p))):
        fn.restype, fn.argtypes = res, args
    return user, com, shell


def _hidden_taskbar_edges(user, shell, hwnd):
    """Which screen edges have an auto-hide taskbar: a maximized window has to leave it a sliver."""
    mi = MONITORINFO(cbSize=ctypes.sizeof(MONITORINFO))
    if not user.GetMonitorInfoW(user.MonitorFromWindow(hwnd, 2), ctypes.byref(mi)):
        return []
    return [e for e in range(4) if shell.SHAppBarMessage(
        0xB, ctypes.byref(APPBARDATA(cbSize=ctypes.sizeof(APPBARDATA), uEdge=e, rc=mi.rcMonitor)))]


def _take_caption(hwnd):
    """Subclass the window so the page gets the caption's space. Must run on the window's thread."""
    user, com, shell = _load()
    proc_t = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, ctypes.c_void_p, ctypes.c_uint, ctypes.c_size_t,
                                ctypes.c_ssize_t, ctypes.c_size_t, ctypes.c_size_t)

    def calc(h, w, l):
        rect = RECT.from_address(l)
        top = rect.top
        res = com.DefSubclassProc(h, WM_NCCALCSIZE, w, l)       # keeps the side and bottom resize edges
        has_caption = user.GetWindowLongW(h, -16) & WS_CAPTION == WS_CAPTION
        if not has_caption or user.IsIconic(h):                 # full screen, or minimized
            return res
        rect.top = top
        if user.IsZoomed(h):
            # A maximized window hangs over the screen edge by the width of its frame.
            dpi = user.GetDpiForWindow(h)
            rect.top += user.GetSystemMetricsForDpi(33, dpi) + user.GetSystemMetricsForDpi(92, dpi)
            for edge in _hidden_taskbar_edges(user, shell, h):
                name = ("left", "top", "right", "bottom")[edge]
                setattr(rect, name, getattr(rect, name) + (2 if edge < 2 else -2))
        return 0

    was = {"away": False, "returning": False}       # away: maximized or minimized

    def moved(h, msg, w, l):
        """Coming back from maximized or minimized, WinForms sets the size again itself and adds
        a caption's height, so the window would grow each time. Windows already has it right:
        ignore any resizing asked for during that moment (see WM_WINDOWPOSCHANGING)."""
        away = bool(user.IsZoomed(h) or user.IsIconic(h))
        if was["returning"] or away or not was["away"]:
            was["away"] = away
            return com.DefSubclassProc(h, msg, w, l)
        was["returning"] = True
        try:
            return com.DefSubclassProc(h, msg, w, l)
        finally:
            was.update(away=False, returning=False)

    def proc(h, msg, w, l, _id, _data):
        try:
            if msg in (WM_SIZE, WM_WINDOWPOSCHANGED):
                return moved(h, msg, w, l)
            if msg == WM_WINDOWPOSCHANGING and was["returning"]:
                flags = ctypes.c_uint.from_address(l + 2 * ctypes.sizeof(ctypes.c_void_p) + 16)
                flags.value |= 0x3          # SWP_NOSIZE | SWP_NOMOVE
            if msg == WM_NCCALCSIZE:
                return calc(h, w, l)
            if msg == WM_GRAB:
                user.ReleaseCapture()
                pt = POINT()
                user.GetCursorPos(ctypes.byref(pt))
                user.PostMessageW(h, WM_NCLBUTTONDOWN, w, (pt.y & 0xFFFF) << 16 | (pt.x & 0xFFFF))
                return 0
            if msg == WM_NCDESTROY:
                com.RemoveWindowSubclass(ctypes.c_void_p(h), _keep[h], ctypes.c_size_t(1))
        except Exception as e:
            applog.write(f"Title bar: {e}")
        return com.DefSubclassProc(h, msg, w, l)

    cb = proc_t(proc)
    if not com.SetWindowSubclass(ctypes.c_void_p(hwnd), cb, ctypes.c_size_t(1), ctypes.c_size_t(0)):
        raise OSError("SetWindowSubclass failed")
    _keep[hwnd] = cb
    # NOSIZE | NOMOVE | NOZORDER | NOACTIVATE | FRAMECHANGED: recalculate the frame now
    user.SetWindowPos(hwnd, None, 0, 0, 0, 0, 0x37)


def _allow_drag_regions(api):
    """Have WebView2 honor `app-region: drag`. It only counts if set before the first page
    loads, and pywebview loads that page the moment the browser is ready, so go just ahead of it."""
    from webview.platforms.edgechromium import EdgeChrome
    original = EdgeChrome.on_webview_ready

    def ready(self, sender, args):
        if args.IsSuccess and api._frame:
            try:
                sender.CoreWebView2.Settings.IsNonClientRegionSupportEnabled = True
                api._frame = "native"
            except Exception as e:          # an old WebView2: the page drags the window itself
                applog.write(f"Title bar: no native dragging ({e})")
        return original(self, sender, args)

    EdgeChrome.on_webview_ready = ready


def attach(window, api):
    """Call between create_window and webview.start."""
    if sys.platform != "win32":
        return

    def before_show():
        try:
            hwnd = window.native.Handle.ToInt64()
            _take_caption(hwnd)
            api._hwnd, api._frame = hwnd, "page"
        except Exception as e:
            applog.write(f"Title bar: keeping the Windows one ({e})")
    window.events.before_show += before_show
    try:
        _allow_drag_regions(api)
    except Exception as e:
        applog.write(f"Title bar: no native dragging ({e})")


def action(hwnd, what):
    """A button or edge on the page's bar. Everything is posted, so nothing here can hang."""
    user = _load()[0]
    if what in GRAB:
        # The button may already be up again; grabbing then would glue the window to the pointer.
        primary = 2 if user.GetSystemMetrics(23) else 1
        if user.GetAsyncKeyState(primary) & 0x8000:
            user.PostMessageW(hwnd, WM_GRAB, GRAB[what], 0)
    elif what == "minimize":
        user.PostMessageW(hwnd, WM_SYSCOMMAND, SC_MINIMIZE, 0)
    elif what == "maximize":
        user.PostMessageW(hwnd, WM_SYSCOMMAND, SC_RESTORE if user.IsZoomed(hwnd) else SC_MAXIMIZE, 0)
    elif what == "close":
        user.PostMessageW(hwnd, WM_CLOSE, 0, 0)
    else:
        raise ValueError(f"Unknown window action {what!r}")


def maximized(hwnd):
    return bool(_load()[0].IsZoomed(hwnd))
