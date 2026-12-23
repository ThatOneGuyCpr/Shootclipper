"""A stand-in for api.anthropic.com on localhost, so the real anthropic SDK builds and sends
real requests without a key or a bill. Used by the tests and by the Windows rehearsal
(rehearsal.py). The app itself never starts it.
"""
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


class FakeClaude:
    """Set `on_request` (or use `answers`) to say what comes back; every request body is kept
    in `requests`. `models` is what the Models API lists: [(id, created_at), ...]."""

    def __init__(self):
        self.requests = []
        self.answers = {}          # schema property name -> object to return
        self.on_request = None     # fn(body) -> (obj | str, stop_reason) | ("__error__", status, message)
        self.usage = {"input_tokens": 1000, "output_tokens": 200}
        self.models = []

    def schema_props(self, body):
        fmt = (body.get("output_config") or {}).get("format") or {}
        return set((fmt.get("schema") or {}).get("properties") or {})

    def reply(self, body):
        if self.on_request:
            out = self.on_request(body)
            if out is not None:
                return out
        props = self.schema_props(body)
        for key, obj in self.answers.items():
            if key in props:
                return (obj(body) if callable(obj) else obj), "end_turn"
        if not props:
            return "notes", "end_turn"
        raise AssertionError(f"FakeClaude has no answer for a schema with {sorted(props)}")


def serve(fake):
    class Handler(BaseHTTPRequestHandler):
        def _send(self, status, payload, ctype="application/json"):
            self.send_response(status)
            self.send_header("content-type", ctype)
            self.send_header("content-length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def do_GET(self):
            if self.path.split("?")[0] != "/v1/models":
                return self._send(404, b"{}")
            data = [{"type": "model", "id": i, "display_name": i, "created_at": at} for i, at in fake.models]
            self._send(200, json.dumps({"data": data, "has_more": False,
                                        "first_id": data[0]["id"] if data else None,
                                        "last_id": data[-1]["id"] if data else None}).encode())

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["content-length"])))
            fake.requests.append(body)
            try:
                out = fake.reply(body)
            except AssertionError as e:
                out = ("__error__", 500, str(e))
            if out[0] == "__error__":
                return self._send(out[1], json.dumps(
                    {"type": "error", "error": {"type": "api_error", "message": out[2]}}).encode())
            content, stop = out
            text = content if isinstance(content, str) else json.dumps(content)
            usage = dict(fake.usage)
            message = {"id": "msg_test", "type": "message", "role": "assistant", "model": body["model"],
                       "content": [{"type": "text", "text": text}], "stop_reason": stop,
                       "stop_sequence": None, "usage": usage}
            if not body.get("stream"):
                return self._send(200, json.dumps(message).encode())
            start = dict(message, content=[], stop_reason=None, usage=dict(usage, output_tokens=1))
            events = [
                ("message_start", {"type": "message_start", "message": start}),
                ("content_block_start", {"type": "content_block_start", "index": 0,
                                         "content_block": {"type": "text", "text": ""}}),
                ("content_block_delta", {"type": "content_block_delta", "index": 0,
                                         "delta": {"type": "text_delta", "text": text}}),
                ("content_block_stop", {"type": "content_block_stop", "index": 0}),
                ("message_delta", {"type": "message_delta",
                                   "delta": {"stop_reason": stop, "stop_sequence": None},
                                   "usage": {"output_tokens": usage["output_tokens"]}}),
                ("message_stop", {"type": "message_stop"}),
            ]
            payload = "".join(f"event: {n}\ndata: {json.dumps(d)}\n\n" for n, d in events).encode()
            self._send(200, payload, "text/event-stream")

        def log_message(self, *a):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server
