"""The model clients against a local stand-in server. No real model has been called."""

import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from copilot.llm import GeminiProvider, OpenAICompatProvider, create_provider, pipeline
from copilot.llm.http import ProviderError
from copilot.llm.openai_compat import leaves_this_network
from copilot.llm.prompt import build_request

GOOD = json.dumps({"claims": [{"type": "measurement", "text": "The Living room is 26.4 °C.", "evidence": ["E1"],
                               "quantity": "air_temperature", "value": 26.4, "unit": "degC"}]})


@pytest.fixture
def server():
    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            seen.append({"path": self.path, "headers": dict(self.headers), "body": body})
            status, reply = replies.pop(0) if len(replies) > 1 else replies[0]
            data = reply.encode() if isinstance(reply, str) else json.dumps(reply).encode()
            self.send_response(status)
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *a):
            pass

    seen, replies = [], []
    s = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=s.serve_forever, daemon=True).start()
    s.url, s.seen, s.replies = f"http://127.0.0.1:{s.server_port}", seen, replies
    yield s
    s.shutdown()


def openai_reply(text):
    return {"model": "test-model", "choices": [{"message": {"content": text}}]}


def test_local_server_gets_schema_and_image_and_its_answer_passes_the_gate(server, pack, inv, policy):
    server.replies.append((200, openai_reply(GOOD)))
    p = OpenAICompatProvider(f"{server.url}/v1", "m", sees_images=True)
    out = pipeline.run(p, pack, inv, policy, [b"jpeg"])
    assert out.first_pass_ok and out.note is None and out.model == "test-model"
    sent = server.seen[0]
    assert sent["path"] == "/v1/chat/completions"
    assert sent["body"]["response_format"]["json_schema"]["schema"]["required"] == ["claims"]
    assert sent["body"]["messages"][1]["content"][1]["image_url"]["url"].startswith("data:image/jpeg;base64,")


def test_gemini_key_travels_in_a_header_and_thoughts_are_dropped(server, pack, policy):
    server.replies.append((200, {"modelVersion": "v", "candidates": [{"content": {"parts": [
        {"text": "thinking", "thought": True}, {"text": GOOD}]}}]}))
    p = GeminiProvider("secret-key", "some-model", base_url=server.url)
    assert p.generate(build_request(pack, policy)).text == GOOD
    sent = server.seen[0]
    assert "secret-key" not in sent["path"] and sent["headers"]["X-Goog-Api-Key"] == "secret-key"


@pytest.mark.parametrize("reply", [(500, {"error": "secret-key"}), (200, "not json"), (200, {"candidates": []})])
def test_failures_raise_one_safe_error(server, pack, policy, reply):
    server.replies.append(reply)
    with pytest.raises(ProviderError) as e:
        GeminiProvider("secret-key", "m", base_url=server.url).generate(build_request(pack, policy))
    assert "secret-key" not in str(e.value)


def test_nobody_listening_is_a_provider_error(pack, policy):
    with pytest.raises(ProviderError):
        OpenAICompatProvider("http://127.0.0.1:9/v1", "m", timeout_s=2).generate(build_request(pack, policy))


def test_a_bad_first_answer_is_repaired_once_and_recorded(server, pack, inv, policy):
    server.replies += [(200, openai_reply("Sure! It is warm.")), (200, openai_reply(GOOD))]
    out = pipeline.run(OpenAICompatProvider(server.url, "m"), pack, inv, policy)
    assert out.attempts == 2 and not out.first_pass_ok and out.note is None


@pytest.mark.parametrize("url, leaves", [
    ("http://127.0.0.1:8080/v1", False), ("http://192.168.1.4/v1", False), ("http://pi.local/v1", False),
    ("https://api.example.com/v1", True), ("http://8.8.8.8/v1", True)])
def test_only_addresses_on_this_network_count_as_local(url, leaves):
    assert leaves_this_network(url) is leaves


def test_gemini_without_a_key_is_refused(policy, monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    with pytest.raises(ValueError, match="GEMINI_API_KEY"):
        create_provider("gemini", policy)
