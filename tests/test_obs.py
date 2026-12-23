"""Recording from the 2K bin, against a small stand-in for OBS's remote control. (The client was
also checked by hand against a real OBS 30.)"""
import base64
import hashlib
import json
import socket
import struct
import threading
import time

import pytest

from clipper import db, obs
from clipper.api import Api

PASSWORD = "sekrit"


def b64sha(text):
    return base64.b64encode(hashlib.sha256(text.encode()).digest()).decode()


class FakeObs:
    def __init__(self, folder, fail_start=False):
        self.folder, self.fail_start = folder, fail_start
        self.active, self.path, self.conns, self.n = False, "", [], 0
        self.sock = socket.create_server(("127.0.0.1", 0))
        self.port = self.sock.getsockname()[1]
        threading.Thread(target=self.accept, daemon=True).start()

    def accept(self):
        while True:
            try:
                c, _ = self.sock.accept()
            except OSError:
                return
            threading.Thread(target=self.serve, args=(c,), daemon=True).start()

    @staticmethod
    def send(c, obj, op=1):
        data = json.dumps(obj).encode() if not isinstance(obj, bytes) else obj
        head = bytes([0x80 | op]) + (bytes([len(data)]) if len(data) < 126 else b"\x7e" + struct.pack(">H", len(data)))
        for part in (head + data[:5], data[5:]):        # split mid-frame, as a network may
            c.sendall(part)
            time.sleep(0.005)

    @staticmethod
    def read(f):
        a, b = f.read(2)
        n = b & 0x7F
        n = struct.unpack(">H", f.read(2))[0] if n == 126 else n
        assert b & 0x80, "client frames must be masked"
        mask = f.read(4)
        return json.loads(bytes(x ^ mask[i % 4] for i, x in enumerate(f.read(n))))

    def event(self, state, path=""):
        for c in list(self.conns):
            try:
                self.send(c, {"op": 5, "d": {"eventType": "RecordStateChanged", "eventIntent": 64, "eventData": {
                    "outputActive": self.active, "outputState": f"OBS_WEBSOCKET_OUTPUT_{state}", "outputPath": path}}})
            except OSError:
                self.conns.remove(c)

    def finish(self):
        self.active = False
        self.event("STOPPING")
        self.event("STOPPED", self.path)

    def serve(self, c):
        f = c.makefile("rb")
        while f.readline().strip():
            pass
        c.sendall(b"HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\n\r\n")
        self.send(c, {"op": 0, "d": {"rpcVersion": 1, "authentication": {"salt": "s", "challenge": "c"}}})
        d = self.read(f)["d"]
        if d["authentication"] != b64sha(b64sha(PASSWORD + "s") + "c"):
            self.send(c, struct.pack(">H", 4009) + b"nope", op=8)
            return c.close()
        self.send(c, {"op": 2, "d": {"negotiatedRpcVersion": 1}})
        self.conns.append(c)
        try:
            while True:
                r = self.read(f)["d"]
                data, after = {}, None
                if r["requestType"] == "GetRecordStatus":
                    data = {"outputActive": self.active}
                elif r["requestType"] == "StartRecord":
                    self.n += 1
                    self.path = str(self.folder / f"2026-12-23 {self.n}.mkv")
                    if self.fail_start:
                        after = lambda: self.event("STOPPED")
                    else:
                        self.active = True
                        open(self.path, "wb").write(b"video")
                        after = lambda: self.event("STARTED", self.path)
                elif r["requestType"] == "StopRecord":
                    data, after = {"outputPath": self.path}, self.finish
                self.send(c, {"op": 7, "d": {"requestType": r["requestType"], "requestId": r["requestId"],
                                             "requestStatus": {"result": True, "code": 100}, "responseData": data}})
                if after:
                    after()
        except (OSError, ValueError):
            pass


@pytest.fixture
def bin_(cfg, tmp_path, monkeypatch):
    game, videos = tmp_path / "2K", tmp_path / "Videos"
    game.mkdir()
    videos.mkdir()
    fake = FakeObs(videos)
    monkeypatch.setattr(obs, "settings", lambda: {"enabled": True, "port": fake.port, "password": PASSWORD, "auth": True})
    monkeypatch.setattr(obs, "saved_password", lambda: "")
    api = Api()
    api._cfg["gameplay_dir"] = str(game)
    iid = db.add_interview("Cornette shoot")
    db.add_clips(iid, [{"title": t, "start": 0, "end": 70, "gameplay_wrestlers": ["Bret Hart", "Owen Hart"]} for t in "ab"])
    ids = [c["id"] for c in db.list_clips(iid)]
    api.bin_add(ids[0]), api.bin_add(ids[1])
    yield api, fake, ids, game
    fake.sock.close()


def until(fn, limit=8):
    end = time.time() + limit
    while time.time() < end:
        if fn():
            return
        time.sleep(0.05)
    raise AssertionError("timed out")


@pytest.mark.parametrize("stop_in", ["app", "obs"])
def test_recording_is_named_and_attached(bin_, stop_in):
    api, fake, ids, game = bin_
    assert api.obs_record([ids[0]])["data"] == "Bret Hart vs Owen Hart"
    rec = api.poll()["data"]["recording"]
    assert sorted(rec["ids"]) == ids and rec["need"] == 140          # both clips share the match
    assert "Already recording" in api.obs_record(ids)["error"]
    if stop_in == "app":
        api.obs_stop()
    else:
        fake.finish()
    until(lambda: api.poll()["data"]["recording"] is None and "attached" in "\n".join(api._log_lines))
    want = game / "Bret Hart vs Owen Hart.mkv"
    assert want.read_bytes() == b"video" and {db.get_clip(i)["gameplay"] for i in ids} == {str(want)}
    assert (fake.folder / "2026-12-23 1.mkv").exists()               # OBS's own copy is left alone
    assert "will run out" in "\n".join(api._log_lines)               # far shorter than 2:20


def test_problems_say_what_to_do(bin_, monkeypatch):
    api, fake, ids, _ = bin_
    fake.active = True
    assert "already recording something" in api.obs_record(ids)["error"]
    fake.active = False
    fake.fail_start = True
    assert "couldn't start recording" in api.obs_record(ids)["error"]
    good = obs.settings()
    monkeypatch.setattr(obs, "settings", lambda: dict(good, password="old"))
    assert "didn't accept the password" in api.obs_record(ids)["error"]
    monkeypatch.setattr(obs, "settings", lambda: dict(good, enabled=False))
    assert "Enable WebSocket server" in api.obs_record(ids)["error"]
    monkeypatch.setattr(obs, "settings", lambda: dict(good, port=9))
    assert "Open OBS first" in api.obs_record(ids)["error"]
    assert api.poll()["data"]["recording"] is None


def test_obs_closing_mid_match_ends_the_recording(bin_):
    api, fake, ids, _ = bin_
    api.obs_record(ids)
    for c in fake.conns:
        c.shutdown(socket.SHUT_RDWR)
    until(lambda: api.poll()["data"]["recording"] is None)
    until(lambda: "OBS closed the connection" in "\n".join(api._log_lines))


def test_password_is_read_from_obs_itself(tmp_path, monkeypatch):
    monkeypatch.setattr(obs, "_obs_dir", lambda: tmp_path)
    assert obs.settings() is None
    (tmp_path / "global.ini").write_text("\ufeff[General]\nX=1\n[OBSWebSocket]\nServerEnabled=true\nServerPort=4460\n"
                                         "ServerPassword=a%b\nAuthRequired=true\n", encoding="utf-8")
    assert obs.settings() == {"enabled": True, "port": 4460, "password": "a%b", "auth": True}
    new = tmp_path / "plugin_config" / "obs-websocket"
    new.mkdir(parents=True)
    (new / "config.json").write_text(json.dumps({"server_enabled": False, "server_port": 4455,
                                                 "server_password": "z", "auth_required": True}))
    assert obs.settings() == {"enabled": False, "port": 4455, "password": "z", "auth": True}
