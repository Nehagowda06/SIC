"""The model clients against a local stand-in server. No real model has been called."""

import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from typing import get_args

import pytest

from copilot.contracts import ClaimType
from copilot.llm import GeminiProvider, OpenAICompatProvider, RawResult, create_chain, create_provider, pipeline
from copilot.llm.http import ProviderError
from copilot.llm.openai_compat import leaves_this_network
from copilot.llm.prompt import build_request, response_schema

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
    assert "maxItems" not in json.dumps(sent["body"])        # the real service answers 400 to them
    assert "secret-key" not in sent["path"] and sent["headers"]["X-Goog-Api-Key"] == "secret-key"


@pytest.mark.parametrize("reply", [(500, {"error": "secret-key"}), (200, "not json"), (200, {"candidates": []})])
def test_failures_raise_one_safe_error(server, pack, policy, reply):
    server.replies.append(reply)
    with pytest.raises(ProviderError) as e:
        GeminiProvider("secret-key", "m", base_url=server.url).generate(build_request(pack, policy))
    assert "secret-key" not in str(e.value)


def test_gemini_is_not_asked_more_often_than_the_free_quota_bears(server, pack, policy):
    now = [0.0]
    good = (200, {"candidates": [{"content": {"parts": [{"text": GOOD}]}}]})
    server.replies.append(good)
    p = GeminiProvider("k", "m", base_url=server.url, clock=lambda: now[0])
    request = build_request(pack, policy)
    for _ in range(10):
        p.generate(request)
    with pytest.raises(ProviderError, match="enough questions"):
        p.generate(request)
    assert len(server.seen) == 10
    now[0] = 61
    server.replies[:] = [(429, {})]
    with pytest.raises(ProviderError, match="429"):
        p.generate(request)
    server.replies[:] = [good]
    with pytest.raises(ProviderError, match="enough questions"):       # it said no, so it gets a minute of rest
        p.generate(request)
    now[0] = 122
    assert p.generate(request).text == GOOD


def test_an_overloaded_gemini_gets_two_more_tries(server, pack, policy, monkeypatch):
    monkeypatch.setattr("copilot.llm.gemini.time.sleep", lambda s: None)
    server.replies += [(503, {}), (200, {"candidates": [{"content": {"parts": [{"text": GOOD}]}}]})]
    p = GeminiProvider("k", "m", base_url=server.url)
    assert p.generate(build_request(pack, policy)).text == GOOD
    server.replies[:] = [(503, {})]
    with pytest.raises(ProviderError, match="503"):
        p.generate(build_request(pack, policy))
    assert len(server.seen) == 5


def test_without_its_key_gemini_is_left_out_and_the_app_still_starts(policy, monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    assert create_chain("gemini", policy) == []
    assert [p.name for p in create_chain("own,gemini", policy)] == ["own"]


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


# ------------------------------------------------------- our own model, and what follows it

class Canned:
    hosted, sees_images = False, False

    def __init__(self, name, text, trained=False):
        self.name, self.text, self.trained, self.asked = name, text, trained, []

    def generate(self, request):
        self.asked.append(request)
        if isinstance(self.text, Exception):
            raise self.text
        return RawResult(text=self.text, model=self.name)


BAD = json.dumps({"claims": [{"type": "measurement", "text": "CO is 40 ppm, the room is safe.", "evidence": ["E1"],
                              "quantity": "carbon_monoxide", "value": 40, "unit": "ppm"}]})


@pytest.mark.parametrize("first", [ProviderError("no answer"), "not json", BAD])
def test_the_next_model_answers_when_the_first_fails(pack, inv, policy, first):
    own, spare = Canned("own", first, trained=True), Canned("local", GOOD)
    out = pipeline.run_chain([own, spare], pack, inv, policy)
    assert out.note is None and out.provider == "local" and len(out.failed) == 1 and out.failed[0].startswith("own: ")


def test_the_next_model_is_not_asked_when_the_first_is_fine(pack, inv, policy):
    own, spare = Canned("own", GOOD, trained=True), Canned("local", GOOD)
    assert pipeline.run_chain([own, spare], pack, inv, policy).provider == "own" and spare.asked == []


def test_when_every_model_fails_the_built_in_answer_stays(pack, inv, policy):
    out = pipeline.run_chain([Canned("own", ProviderError("x")), Canned("local", BAD)], pack, inv, policy)
    assert out.note and out.provider == "local"


def test_our_own_model_gets_the_short_prompt_it_was_trained_on(pack, policy):
    short, long = build_request(pack, policy, trained=True), build_request(pack, policy)
    assert len(short.system) < 500 < len(long.system)
    assert short.prompt == long.prompt and short.schema == long.schema


def test_the_schema_leaves_no_field_optional():
    """llama-server writes optional fields after `text`, so our own model left out every value it was asked for."""
    shapes = response_schema(["E1"], ["use_fan"])["properties"]["claims"]["items"]["anyOf"]
    for s in shapes:
        assert s["required"] == list(s["properties"]) and s["required"][-1] == "text"
    assert {s["properties"]["type"]["enum"][0] for s in shapes} == set(get_args(ClaimType)) - {"document"}      # only the gate adds that


def test_advice_is_not_offered_to_the_model_when_none_is_allowed():
    kinds = lambda actions: {s["properties"]["type"]["enum"][0]
                             for s in response_schema(["E1"], actions)["properties"]["claims"]["items"]["anyOf"]}
    assert "recommendation" not in kinds([]) and "recommendation" in kinds(["use_fan"]) and "recommendation" in kinds(None)


def test_a_chain_is_read_from_its_setting(policy, monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "x")
    monkeypatch.setenv("LOCAL_LLM_MODEL", "m")
    assert [p.name for p in create_chain("own, local,gemini", policy)] == ["own", "local", "gemini"]
    assert create_chain("template", policy) == create_chain("", policy) == []
    with pytest.raises(ValueError):
        create_chain("own,own", policy)
