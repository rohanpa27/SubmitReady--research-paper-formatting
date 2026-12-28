"""Runs the real SDK against a local stand-in, to check the request and reply handling."""
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from app.engine import llm


@pytest.fixture
def fake_api(monkeypatch):
    seen, reply = {}, {"stop": "end_turn", "text": '{"ok": true}'}

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            seen["path"], seen["beta"] = self.path, self.headers.get("anthropic-beta")
            seen["body"] = json.loads(self.rfile.read(int(self.headers["content-length"])))
            message = {"id": "msg_1", "type": "message", "role": "assistant", "model": "claude-opus-5-6",
                       "content": [], "stop_reason": None, "stop_sequence": None,
                       "usage": {"input_tokens": 1, "output_tokens": 1}}
            events = [("message_start", {"message": message}),
                      ("content_block_start", {"index": 0, "content_block": {"type": "text", "text": ""}}),
                      ("content_block_delta", {"index": 0, "delta": {"type": "text_delta", "text": reply["text"]}}),
                      ("content_block_stop", {"index": 0}),
                      ("message_delta", {"delta": {"stop_reason": reply["stop"], "stop_sequence": None}, "usage": {"output_tokens": 2}}),
                      ("message_stop", {})]
            self.send_response(200)
            self.send_header("content-type", "text/event-stream")
            self.end_headers()
            for name, data in events:
                self.wfile.write(f"event: {name}\ndata: {json.dumps({'type': name, **data})}\n\n".encode())

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setenv("ANTHROPIC_BASE_URL", f"http://127.0.0.1:{server.server_port}")
    for name in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(llm.config, "ANTHROPIC_API_KEY", "test-key")
    yield seen, reply
    server.shutdown()


def test_request_shape_and_reply(fake_api):
    seen, _ = fake_api
    assert llm.ask_json("system", "content", {"type": "object"}) == {"ok": True}
    assert seen["path"].startswith("/v1/messages")
    assert "server-side-fallback-2026-07-01" in seen["beta"]
    assert seen["body"]["model"] == "claude-opus-5-6" and seen["body"]["fallbacks"] == "default"
    assert seen["body"]["output_config"]["format"]["type"] == "json_schema"


@pytest.mark.parametrize("stop", ["refusal", "max_tokens"])
def test_unfinished_replies_are_errors(fake_api, stop):
    fake_api[1]["stop"] = stop
    with pytest.raises(llm.LLMError):
        llm.ask_json("s", "c", {"type": "object"})
