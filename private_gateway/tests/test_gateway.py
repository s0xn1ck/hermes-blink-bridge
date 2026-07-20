import importlib.util
import json
import os
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

MODULE_PATH = Path(__file__).parents[1] / "gateway.py"
os.environ.setdefault("BLINK_API_TOKEN", "test-blink-token")
os.environ.setdefault("API_SERVER_KEY", "test-hermes-key")
spec = importlib.util.spec_from_file_location("blink_private_gateway", MODULE_PATH)
assert spec and spec.loader
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


class FakeResponse:
    def __init__(self, status_code=200, content=b'{}', headers=None):
        self.status_code = status_code
        self.content = content
        self.headers = headers or {"content-type": "application/json"}

    def json(self):
        return json.loads(self.content)


class FakeClient:
    def __init__(self):
        self.calls = []
        self.responses = []

    async def request(self, method, url, **kwargs):
        self.calls.append((method, url, kwargs))
        if self.responses:
            return self.responses.pop(0)
        return FakeResponse()


@pytest.fixture
def client(monkeypatch):
    fake = FakeClient()
    monkeypatch.setattr(module, "upstream", fake)
    async def transcribe_wav(audio):
        assert audio.startswith(b"RIFF")
        return "spoken prompt"

    app = module.create_app(
        "blink-token",
        "hermes-key",
        "http://127.0.0.1:8642",
        g2_wait_seconds=0,
        g2_poll_seconds=0,
        transcribe_wav=transcribe_wav,
    )
    return TestClient(app), fake


def test_transcribes_authenticated_g2_wav_without_forwarding_audio(client):
    http, fake = client
    auth = {"Authorization": "Bearer blink-token", "Content-Type": "audio/wav"}
    response = http.post("/v1/audio/transcriptions", content=b"RIFF" + b"voice" * 9, headers=auth)
    assert response.status_code == 200
    assert response.json() == {"text": "spoken prompt"}
    assert not fake.calls


def test_transcription_rejects_wrong_type_and_oversized_audio(client):
    http, _ = client
    auth = {"Authorization": "Bearer blink-token"}
    assert http.post("/v1/audio/transcriptions", content=b"RIFF" + b"voice" * 9, headers=auth).status_code == 415
    response = http.post(
        "/v1/audio/transcriptions",
        content=b"R" * (1_000_045),
        headers={**auth, "Content-Type": "audio/wav"},
    )
    assert response.status_code == 413


def test_requires_dedicated_blink_token(client):
    http, fake = client
    assert http.get("/health").status_code == 401
    assert http.get("/health", headers={"Authorization": "Bearer wrong"}).status_code == 403
    assert not fake.calls


def test_proxies_allowed_route_and_injects_upstream_key(client):
    http, fake = client
    response = http.get("/api/sessions", headers={"Authorization": "Bearer blink-token"})
    assert response.status_code == 200
    method, url, kwargs = fake.calls[0]
    assert method == "GET"
    assert url == "http://127.0.0.1:8642/api/sessions"
    assert kwargs["headers"]["Authorization"] == "Bearer hermes-key"


def test_rejects_unlisted_route_and_method(client):
    http, fake = client
    auth = {"Authorization": "Bearer blink-token"}
    assert http.get("/api/config", headers=auth).status_code == 404
    assert http.delete("/api/sessions", headers=auth).status_code == 405
    assert not fake.calls


def test_only_accepts_loopback_upstream():
    with pytest.raises(ValueError, match="loopback"):
        module.create_app("a", "b", "http://192.168.1.3:8642")


def test_cors_preflight_allows_required_headers(client):
    http, _ = client
    response = http.options(
        "/v1/runs",
        headers={
            "Origin": "null",
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "authorization,content-type,x-hermes-blink-device",
        },
    )
    assert response.status_code == 200
    assert response.headers["access-control-allow-origin"] == "*"


def test_native_add_agent_requires_dedicated_token(client):
    http, fake = client
    body = {"model": "openclaw", "messages": [{"role": "user", "content": "hello"}]}
    assert http.post("/", json=body).status_code == 401
    assert http.post("/", json=body, headers={"Authorization": "Bearer wrong"}).status_code == 403
    assert not fake.calls


def test_native_add_agent_rejects_invalid_messages(client):
    http, fake = client
    auth = {"Authorization": "Bearer blink-token"}
    assert http.post("/", json={"model": "openclaw"}, headers=auth).status_code == 400
    assert http.post("/", json={"messages": []}, headers=auth).status_code == 400
    assert http.post(
        "/",
        json={"messages": [{"role": "assistant", "content": "not a user prompt"}]},
        headers=auth,
    ).status_code == 400
    assert not fake.calls


def test_native_add_agent_runs_hermes_and_returns_clean_openai_response(client):
    http, fake = client
    fake.responses = [
        FakeResponse(202, b'{"run_id":"run_123","status":"started"}'),
        FakeResponse(200, json.dumps({
            "run_id": "run_123",
            "status": "completed",
            "output": "## Answer\nUse **Hermes**. See https://example.com/a.\n```python\nprint('secret')\n```",
        }).encode()),
    ]
    response = http.post(
        "/",
        json={
            "model": "openclaw",
            "messages": [
                {"role": "user", "content": "Earlier question"},
                {"role": "assistant", "content": "Earlier answer"},
                {"role": "user", "content": "What should I use?"},
            ],
        },
        headers={
            "Authorization": "Bearer blink-token",
            "x-openclaw-agent-id": "main",
        },
    )
    assert response.status_code == 200
    payload = response.json()
    assert payload["object"] == "chat.completion"
    assert payload["model"] == "hermes"
    text = payload["choices"][0]["message"]["content"]
    assert text == "Answer Use Hermes. See [link]. [code]"
    assert len(text) <= 400

    method, url, kwargs = fake.calls[0]
    assert method == "POST"
    assert url == "http://127.0.0.1:8642/v1/runs"
    run_body = json.loads(kwargs["content"])
    assert run_body["input"] == "What should I use?"
    assert run_body["session_id"] == "even-g2-native-main"
    assert run_body["conversation_history"] == [
        {"role": "user", "content": "Earlier question"},
        {"role": "assistant", "content": "Earlier answer"},
    ]
    assert kwargs["headers"]["Authorization"] == "Bearer hermes-key"
    assert kwargs["headers"]["X-Hermes-Session-Key"] == "even-g2-native-main"


def test_native_add_agent_returns_honest_ack_when_run_is_still_active(client):
    http, fake = client
    fake.responses = [
        FakeResponse(202, b'{"run_id":"run_slow","status":"started"}'),
        FakeResponse(200, b'{"run_id":"run_slow","status":"running"}'),
    ]
    response = http.post(
        "/",
        json={"model": "openclaw", "messages": [{"role": "user", "content": "Research this deeply"}]},
        headers={"Authorization": "Bearer blink-token"},
    )
    assert response.status_code == 200
    text = response.json()["choices"][0]["message"]["content"]
    assert "still working" in text.lower()
    assert "Hermes Blink" in text
    assert "Telegram" not in text


def test_native_add_agent_surfaces_approval_and_failure_without_leaking_upstream(client):
    http, fake = client
    auth = {"Authorization": "Bearer blink-token"}
    request = {"model": "openclaw", "messages": [{"role": "user", "content": "Run a command"}]}

    fake.responses = [
        FakeResponse(202, b'{"run_id":"run_approval","status":"started"}'),
        FakeResponse(200, b'{"run_id":"run_approval","status":"waiting_for_approval"}'),
    ]
    approval = http.post("/", json=request, headers=auth)
    assert "Approval needed" in approval.json()["choices"][0]["message"]["content"]

    fake.responses = [FakeResponse(500, b'{"error":"private upstream detail"}')]
    failed = http.post("/", json=request, headers=auth)
    assert failed.status_code == 502
    assert "private upstream detail" not in failed.text


def test_one_gateway_serves_native_agent_and_blink_app_with_same_credential(client):
    http, fake = client
    auth = {"Authorization": "Bearer blink-token"}
    fake.responses = [
        FakeResponse(202, b'{"run_id":"run_native","status":"started"}'),
        FakeResponse(200, b'{"run_id":"run_native","status":"completed","output":"native ok"}'),
        FakeResponse(200, b'{"sessions":[]}'),
    ]

    native = http.post(
        "/",
        json={"model": "openclaw", "messages": [{"role": "user", "content": "hello"}]},
        headers=auth,
    )
    blink = http.get("/api/sessions", headers=auth)

    assert native.status_code == 200
    assert native.json()["choices"][0]["message"]["content"] == "native ok"
    assert blink.status_code == 200
    assert [call[1] for call in fake.calls] == [
        "http://127.0.0.1:8642/v1/runs",
        "http://127.0.0.1:8642/v1/runs/run_native",
        "http://127.0.0.1:8642/api/sessions",
    ]
