"""Starts and stops OBS recordings from the 2K bin.

OBS 28 and newer include a remote control (obs-websocket 5) on this PC only, port 4455. The app
reads the port and password from OBS's own settings file when you press Record, so there's
nothing to paste; a password saved in Settings is the fallback for a portable OBS. The small
WebSocket client here covers just what that protocol needs.
"""
import base64
import configparser
import hashlib
import json
import os
import socket
import struct
import threading
import time
from pathlib import Path

from . import config

PORT = 4455
OUTPUT_EVENTS = 1 << 6           # subscribe only to recording/streaming state changes
TURN_ON = ("In OBS, open Tools > WebSocket Server Settings, tick “Enable WebSocket server”, press OK, "
           "then try again.")


class ObsError(RuntimeError):
    pass


# ── OBS's own settings ──────────────────────────────────────────────────────

def _obs_dir():
    if os.name == "nt":
        return Path(os.environ.get("APPDATA", Path.home())) / "obs-studio"
    return Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "obs-studio"


def settings():
    """{"enabled", "port", "password", "auth"} from OBS's settings, or None if they aren't there."""
    f = _obs_dir() / "plugin_config" / "obs-websocket" / "config.json"      # OBS 30.2 and newer
    try:
        d = json.loads(f.read_text(encoding="utf-8-sig"))
        return {"enabled": bool(d.get("server_enabled")), "port": int(d.get("server_port") or PORT),
                "password": d.get("server_password") or "", "auth": bool(d.get("auth_required", True))}
    except (OSError, ValueError):
        pass
    ini = configparser.ConfigParser(interpolation=None, strict=False)
    try:
        ini.read(_obs_dir() / "global.ini", encoding="utf-8-sig")
        s = ini["OBSWebSocket"]
        return {"enabled": s.getboolean("ServerEnabled", False), "port": s.getint("ServerPort", PORT),
                "password": s.get("ServerPassword", ""), "auth": s.getboolean("AuthRequired", True)}
    except (KeyError, ValueError, OSError, configparser.Error):
        return None


def saved_password():
    try:
        import keyring
        return keyring.get_password(config.KEYRING_SERVICE, "obs") or ""
    except Exception:
        return ""


def save_password(text):
    import keyring
    keyring.set_password(config.KEYRING_SERVICE, "obs", text.strip())


# ── the connection ──────────────────────────────────────────────────────────

class Connection:
    def __init__(self, port, password, timeout=6):
        self.buf = b""
        self.ids = 0
        self.events = []
        self.lock = threading.Lock()
        try:
            self.sock = socket.create_connection(("127.0.0.1", port), timeout=timeout)
        except OSError:
            raise ObsError("Couldn't reach OBS. Open OBS first. If it's already open: " + TURN_ON) from None
        try:
            self._handshake(port)
            self._identify(password)
        except ObsError:
            self.close()
            raise
        except (OSError, ValueError, KeyError) as e:
            self.close()
            raise ObsError(f"OBS answered in a way the app didn't expect ({e or type(e).__name__}).") from e

    def _handshake(self, port):
        key = base64.b64encode(os.urandom(16)).decode()
        self.sock.sendall((f"GET / HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nUpgrade: websocket\r\n"
                           f"Connection: Upgrade\r\nSec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n"
                           "Sec-WebSocket-Protocol: obswebsocket.json\r\n\r\n").encode())
        while b"\r\n\r\n" not in self.buf:
            more = self.sock.recv(4096)
            if not more:
                raise ObsError("Something other than OBS is using its remote control port.")
            self.buf += more
        head, _, self.buf = self.buf.partition(b"\r\n\r\n")
        if b" 101 " not in head.split(b"\r\n")[0] + b" ":
            raise ObsError("Something other than OBS is using its remote control port.")

    def _identify(self, password):
        hello = self._wait_op(0)
        d = {"rpcVersion": 1, "eventSubscriptions": OUTPUT_EVENTS}
        auth = hello.get("authentication")
        if auth:
            def h(text):
                return base64.b64encode(hashlib.sha256(text.encode()).digest()).decode()
            d["authentication"] = h(h((password or "") + auth["salt"]) + auth["challenge"])
        self._send({"op": 1, "d": d})
        self._wait_op(2)

    # frames
    def _send(self, obj, opcode=1):
        data = obj if isinstance(obj, bytes) else json.dumps(obj).encode()
        n = len(data)
        head = bytes([0x80 | opcode])
        head += bytes([0x80 | n]) if n < 126 else bytes([0x80 | 126]) + struct.pack(">H", n) if n < 65536 \
            else bytes([0x80 | 127]) + struct.pack(">Q", n)
        mask = os.urandom(4)
        with self.lock:
            self.sock.sendall(head + mask + bytes(b ^ mask[i % 4] for i, b in enumerate(data)))

    def _frame(self):
        """One complete frame out of the buffer as (fin, opcode, payload), or None."""
        b = self.buf
        if len(b) < 2:
            return None
        n, at = b[1] & 0x7F, 2
        if n == 126:
            if len(b) < 4:
                return None
            n, at = struct.unpack(">H", b[2:4])[0], 4
        elif n == 127:
            if len(b) < 10:
                return None
            n, at = struct.unpack(">Q", b[2:10])[0], 10
        if len(b) < at + n:
            return None
        self.buf = b[at + n:]
        return bool(b[0] & 0x80), b[0] & 0x0F, b[at:at + n]

    def recv(self, timeout):
        """The next message, or None if nothing arrives in time."""
        end, whole = time.monotonic() + timeout, b""
        while True:
            f = self._frame()
            if f:
                fin, op, data = f
                if op == 8:
                    code = struct.unpack(">H", data[:2])[0] if len(data) >= 2 else 0
                    if code == 4009:
                        raise ObsError("OBS didn't accept the password. In OBS, open Tools > WebSocket Server "
                                       "Settings > Show Connect Info, copy the password, and save it under "
                                       "Settings > 2K footage > OBS password.")
                    raise ObsError("OBS closed the connection.")
                if op == 9:
                    self._send(data, opcode=10)
                    continue
                if op in (0, 1):
                    whole += data
                    if fin:
                        return json.loads(whole)
                continue
            left = end - time.monotonic()
            if left <= 0 and not whole:
                return None
            self.sock.settimeout(max(0.05, left))
            try:
                more = self.sock.recv(65536)
            except (socket.timeout, TimeoutError):
                continue
            except OSError:
                raise ObsError("OBS closed the connection.") from None
            if not more:
                raise ObsError("OBS closed the connection.")
            self.buf += more

    def _wait_op(self, op, timeout=8, match=lambda d: True):
        end = time.monotonic() + timeout
        while time.monotonic() < end:
            m = self.recv(end - time.monotonic())
            if m is None:
                break
            if m["op"] == op and match(m["d"]):
                return m["d"]
            if m["op"] == 5:
                self.events.append(m["d"])
        raise ObsError("OBS didn't answer in time.")

    def ask(self, request, **data):
        self.ids += 1
        rid = f"sc{self.ids}"
        self._send({"op": 6, "d": {"requestType": request, "requestId": rid, "requestData": data}})
        d = self._wait_op(7, match=lambda d: d.get("requestId") == rid)
        st = d["requestStatus"]
        if not st.get("result"):
            raise ObsError(f"OBS couldn't do that ({st.get('comment') or st.get('code')}).")
        return d.get("responseData") or {}

    def event(self, timeout):
        """The next event, or None."""
        if self.events:
            return self.events.pop(0)
        m = self.recv(timeout)
        return m["d"] if m and m["op"] == 5 else None

    def close(self):
        try:
            self.sock.close()
        except OSError:
            pass


def connect():
    s = settings()
    if s and not s["enabled"]:
        raise ObsError("OBS's remote control is off. " + TURN_ON)
    password = saved_password() or (s or {}).get("password", "")
    try:
        return Connection((s or {}).get("port", PORT), password)
    except ObsError as e:
        own = (s or {}).get("password", "")
        if "password" in str(e) and own and own != password:      # the saved one is stale
            return Connection(s["port"], own)
        raise


# ── one recording at a time ─────────────────────────────────────────────────

class Recorder:
    """Records one matchup. It doesn't matter whether you stop it here, in OBS or with an OBS
    hotkey in the middle of the game: OBS announces the finished file either way."""

    def __init__(self):
        self.lock = threading.Lock()
        self.now = None          # {"ids", "matchup", "need", "started", "stop"}

    def status(self):
        n = self.now
        return {"matchup": n["matchup"], "ids": n["ids"], "need": n["need"],
                "seconds": int(time.time() - n["started"])} if n else None

    def start(self, ids, matchup, need, done, failed):
        """done(ids, matchup, path, seconds) runs when the file is finished."""
        with self.lock:
            if self.now:
                raise ObsError(f"Already recording {self.now['matchup']}. Stop that one first.")
            conn = connect()
            try:
                if conn.ask("GetRecordStatus").get("outputActive"):
                    raise ObsError("OBS is already recording something. Stop it in OBS, then press Record here.")
                conn.ask("StartRecord")
                self._until_started(conn)
            except ObsError:
                conn.close()
                raise
            self.now = {"ids": ids, "matchup": matchup, "need": need, "started": time.time(),
                        "stop": threading.Event()}
        threading.Thread(target=self._watch, args=(conn, self.now, done, failed), daemon=True).start()

    @staticmethod
    def _until_started(conn):
        """OBS says yes to StartRecord even when the recording then fails (bad folder, encoder)."""
        end = time.monotonic() + 8
        while time.monotonic() < end:
            e = conn.event(1)
            if e and e.get("eventType") == "RecordStateChanged":
                state = e["eventData"].get("outputState", "")
                if state.endswith("_STARTED"):
                    return
                if state.endswith("_STOPPED"):
                    break
        raise ObsError("OBS couldn't start recording. Check its recording folder and encoder in OBS's "
                       "Settings > Output.")

    def stop(self):
        n = self.now
        if not n:
            raise ObsError("Nothing is recording.")
        n["stop"].set()

    def _watch(self, conn, now, done, failed):
        path, asked, error = "", 0.0, ""
        try:
            while not path:
                if now["stop"].is_set() and not asked:
                    asked = time.monotonic()
                    path = conn.ask("StopRecord").get("outputPath") or ""
                    if path:                   # it answers before the file is closed
                        self._until_closed(conn)
                        break
                if asked and time.monotonic() - asked > 60:
                    raise ObsError("OBS didn't finish the recording.")
                e = conn.event(0.5)
                if e and e.get("eventType") == "RecordStateChanged" \
                        and e["eventData"].get("outputState", "").endswith("_STOPPED"):
                    path = e["eventData"].get("outputPath") or ""
                    if not path:
                        raise ObsError("OBS stopped without saying where the recording is.")
        except ObsError as e:
            error = str(e)
        except Exception as e:
            error = f"{type(e).__name__}: {e}"
        finally:
            conn.close()
            seconds = time.time() - now["started"]
            self.now = None
        if error:
            failed(now["matchup"], error)
        else:
            done(now["ids"], now["matchup"], path, seconds)

    @staticmethod
    def _until_closed(conn, limit=60):
        end = time.monotonic() + limit
        while time.monotonic() < end:
            e = conn.event(0.5)
            if e and e.get("eventType") == "RecordStateChanged" \
                    and e["eventData"].get("outputState", "").endswith("_STOPPED"):
                return
            if not e and not conn.ask("GetRecordStatus").get("outputActive"):
                return
