"""Nick-only Hermes Blink gateway exposed through Tailscale Serve."""

from __future__ import annotations

import asyncio
import hmac
import ipaddress
import json
import os
import re
import time
import tempfile
import uuid
from collections.abc import AsyncIterator
from collections.abc import Awaitable, Callable
from pathlib import Path

import httpx
from fastapi import FastAPI, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import Response, StreamingResponse

ID = r"[A-Za-z0-9_-]{1,128}"
ALLOWED = [
    ("GET", re.compile(r"^/health$")),
    ("GET", re.compile(r"^/api/sessions$")),
    ("POST", re.compile(r"^/api/sessions$")),
    ("POST", re.compile(r"^/v1/runs$")),
    ("GET", re.compile(rf"^/v1/runs/{ID}$")),
    ("GET", re.compile(rf"^/v1/runs/{ID}/events$")),
    ("POST", re.compile(rf"^/v1/runs/{ID}/stop$")),
    ("POST", re.compile(rf"^/v1/runs/{ID}/approval$")),
]
MAX_BODY = 64 * 1024
MAX_AUDIO_BODY = 1_000_044
G2_MAX_INPUT = 8 * 1024
G2_MAX_OUTPUT = 400
upstream = httpx.AsyncClient(timeout=httpx.Timeout(60, connect=5), follow_redirects=False)


async def _hermes_transcribe_wav(audio: bytes) -> str:
    python = Path.home() / ".hermes/hermes-agent/venv/bin/python3"
    worker = Path(__file__).with_name("transcribe_worker.py")
    if not python.is_file() or not worker.is_file():
        raise RuntimeError("Hermes transcription runtime is unavailable")
    with tempfile.NamedTemporaryFile(suffix=".wav") as wav:
        wav.write(audio)
        wav.flush()
        process = await asyncio.create_subprocess_exec(
            str(python), str(worker), wav.name,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        try:
            stdout, _ = await asyncio.wait_for(process.communicate(), timeout=60)
        except TimeoutError:
            process.kill()
            await process.wait()
            raise RuntimeError("Transcription timed out") from None
    if process.returncode != 0:
        raise RuntimeError("Transcription failed")
    payload = json.loads(stdout)
    text = str(payload.get("text", "")).strip()
    if not text:
        raise RuntimeError("No speech detected")
    return text


def _loopback_origin(origin: str) -> str:
    parsed = httpx.URL(origin)
    if parsed.scheme != "http" or not parsed.host:
        raise ValueError("Hermes upstream must be an http loopback origin")
    try:
        loopback = ipaddress.ip_address(parsed.host).is_loopback
    except ValueError:
        loopback = parsed.host == "localhost"
    if not loopback or str(parsed.path) not in ("", "/") or parsed.query:
        raise ValueError("Hermes upstream must be an http loopback origin")
    return str(parsed).rstrip("/")


def _allowed(method: str, path: str) -> bool:
    return any(method == allowed_method and pattern.fullmatch(path) for allowed_method, pattern in ALLOWED)


def _authenticate(request: Request, blink_token: str) -> None:
    supplied = request.headers.get("authorization", "")
    if not supplied.startswith("Bearer "):
        raise HTTPException(401, "Authentication required")
    if not hmac.compare_digest(supplied[7:], blink_token):
        raise HTTPException(403, "Invalid credential")


def _clean_for_g2(text: str, limit: int = G2_MAX_OUTPUT) -> str:
    """Convert agent output to glanceable plain text for the G2 display."""
    value = str(text or "")
    value = re.sub(r"```[\s\S]*?```", " [code] ", value)
    value = re.sub(r"`[^`\n]+`", " [code] ", value)
    value = re.sub(r"!\[([^\]]*)\]\([^)]+\)", r"\1 [image]", value)
    value = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", value)
    value = re.sub(
        r"https?://\S+",
        lambda match: "[link]" + match.group(0)[len(match.group(0).rstrip(".,;:!?")):],
        value,
    )
    value = re.sub(r"^\s{0,3}#{1,6}\s*", "", value, flags=re.MULTILINE)
    value = re.sub(r"[*_~]", "", value)
    value = re.sub(r"\s+", " ", value).strip()
    if not value:
        return "Hermes finished without a text response."
    if len(value) <= limit:
        return value
    clipped = value[: max(1, limit - 1)].rstrip()
    if " " in clipped:
        clipped = clipped.rsplit(" ", 1)[0]
    return clipped.rstrip(".,;:") + "…"


def _chat_completion(content: str) -> dict:
    return {
        "id": f"chatcmpl_g2_{uuid.uuid4().hex}",
        "object": "chat.completion",
        "created": int(time.time()),
        "model": "hermes",
        "choices": [{
            "index": 0,
            "message": {"role": "assistant", "content": content},
            "finish_reason": "stop",
        }],
    }


def _parse_g2_messages(body: object) -> tuple[str, list[dict[str, str]]]:
    if not isinstance(body, dict) or not isinstance(body.get("messages"), list):
        raise HTTPException(400, "A messages array is required")
    messages = body["messages"]
    if not messages:
        raise HTTPException(400, "A user message is required")

    normalized: list[dict[str, str]] = []
    for item in messages[-20:]:
        if not isinstance(item, dict):
            continue
        role = item.get("role")
        content = item.get("content")
        if role not in ("user", "assistant") or not isinstance(content, str):
            continue
        content = content.strip()
        if content:
            normalized.append({"role": role, "content": content})

    user_indexes = [index for index, item in enumerate(normalized) if item["role"] == "user"]
    if not user_indexes:
        raise HTTPException(400, "A user message is required")
    last_user_index = user_indexes[-1]
    prompt = normalized[last_user_index]["content"]
    if len(prompt.encode("utf-8")) > G2_MAX_INPUT:
        raise HTTPException(413, "Message too large")
    return prompt, normalized[:last_user_index]


def create_app(
    blink_token: str,
    hermes_key: str,
    hermes_origin: str = "http://127.0.0.1:8642",
    *,
    g2_wait_seconds: float = 22,
    g2_poll_seconds: float = 0.25,
    transcribe_wav: Callable[[bytes], Awaitable[str]] | None = None,
) -> FastAPI:
    if len(blink_token) < 1 or len(hermes_key) < 1:
        raise ValueError("Gateway credentials must not be empty")
    origin = _loopback_origin(hermes_origin)
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_methods=["GET", "POST", "OPTIONS"],
        allow_headers=["Authorization", "Content-Type", "X-Hermes-Blink-Device"],
        expose_headers=["Content-Type"],
        max_age=600,
    )
    transcriber = transcribe_wav or _hermes_transcribe_wav

    @app.post("/v1/audio/transcriptions")
    async def transcribe_audio(request: Request) -> dict[str, str]:
        _authenticate(request, blink_token)
        if request.headers.get("content-type", "").split(";", 1)[0].strip() != "audio/wav":
            raise HTTPException(415, "A WAV recording is required")
        audio = await request.body()
        if len(audio) > MAX_AUDIO_BODY:
            raise HTTPException(413, "Recording too large")
        if len(audio) < 45 or not audio.startswith(b"RIFF"):
            raise HTTPException(400, "Invalid WAV recording")
        try:
            text = await transcriber(audio)
        except Exception as exc:
            raise HTTPException(502, "Voice transcription failed") from exc
        return {"text": text}

    @app.post("/")
    async def native_add_agent(request: Request) -> dict:
        """Even App Add Agent compatibility endpoint.

        Even performs speech-to-text and sends an OpenAI-style messages array
        to the configured root URL. This adapter starts a normal Hermes Run and
        returns a display-safe OpenAI chat completion within the G2 deadline.
        """
        _authenticate(request, blink_token)
        raw_body = await request.body()
        if len(raw_body) > MAX_BODY:
            raise HTTPException(413, "Request too large")
        try:
            body = json.loads(raw_body)
        except Exception as exc:
            raise HTTPException(400, "Invalid JSON") from exc
        prompt, history = _parse_g2_messages(body)

        raw_agent_id = request.headers.get("x-openclaw-agent-id", "main")
        agent_id = re.sub(r"[^A-Za-z0-9_-]", "-", raw_agent_id)[:64].strip("-") or "main"
        session_id = f"even-g2-native-{agent_id}"
        headers = {
            "Authorization": f"Bearer {hermes_key}",
            "Content-Type": "application/json",
            "X-Hermes-Session-Key": session_id,
        }
        run_payload = {
            "input": prompt,
            "session_id": session_id,
            "conversation_history": history,
        }
        start = await upstream.request(
            "POST",
            origin + "/v1/runs",
            headers=headers,
            content=json.dumps(run_payload).encode(),
        )
        if start.status_code >= 400:
            raise HTTPException(502, "Hermes is unavailable")
        try:
            run_id = str(start.json()["run_id"])
        except Exception as exc:
            raise HTTPException(502, "Hermes returned an invalid run") from exc
        if not re.fullmatch(ID, run_id):
            raise HTTPException(502, "Hermes returned an invalid run")

        deadline = time.monotonic() + max(0, g2_wait_seconds)
        while True:
            status_response = await upstream.request(
                "GET",
                origin + f"/v1/runs/{run_id}",
                headers=headers,
            )
            if status_response.status_code >= 400:
                raise HTTPException(502, "Hermes run status is unavailable")
            try:
                run = status_response.json()
                status = str(run.get("status", ""))
            except Exception as exc:
                raise HTTPException(502, "Hermes returned an invalid run status") from exc

            if status == "completed":
                return _chat_completion(_clean_for_g2(run.get("output", "")))
            if status == "waiting_for_approval":
                return _chat_completion("Approval needed. Open Hermes Blink to approve or deny this action.")
            if status in ("failed", "cancelled"):
                return _chat_completion("Hermes could not complete that request. Open Hermes Blink for details.")
            if time.monotonic() >= deadline:
                return _chat_completion("Hermes is still working. Open Hermes Blink to follow the run.")
            await asyncio.sleep(max(0, g2_poll_seconds))

    @app.api_route("/{path:path}", methods=["GET", "POST", "PUT", "PATCH", "DELETE"])
    async def proxy(path: str, request: Request) -> Response:
        route = "/" + path
        _authenticate(request, blink_token)
        if not _allowed(request.method, route):
            allowed_path = any(pattern.fullmatch(route) for _, pattern in ALLOWED)
            raise HTTPException(405 if allowed_path else 404, "Route unavailable")

        body = await request.body()
        if len(body) > MAX_BODY:
            raise HTTPException(413, "Request too large")
        if route.endswith("/approval") and body:
            try:
                choice = __import__("json").loads(body).get("choice")
            except Exception as exc:
                raise HTTPException(400, "Invalid approval") from exc
            if choice not in ("once", "deny"):
                raise HTTPException(400, "Invalid approval choice")

        headers = {
            "Authorization": f"Bearer {hermes_key}",
            "Content-Type": request.headers.get("content-type", "application/json"),
        }
        device = request.headers.get("x-hermes-blink-device")
        if device:
            headers["X-Hermes-Blink-Device"] = device[:128]

        if route.endswith("/events"):
            async def events() -> AsyncIterator[bytes]:
                stream_timeout = httpx.Timeout(connect=5, read=90, write=10, pool=5)
                async with httpx.AsyncClient(timeout=stream_timeout, follow_redirects=False) as client:
                    async with client.stream(request.method, origin + route, headers=headers, content=body) as response:
                        if response.status_code >= 400:
                            yield b'event: error\ndata: {"error":"Upstream request failed"}\n\n'
                            return
                        async for chunk in response.aiter_bytes():
                            yield chunk
            return StreamingResponse(events(), media_type="text/event-stream", headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})

        response = await upstream.request(request.method, origin + route, headers=headers, content=body)
        safe_headers = {"Cache-Control": "no-store"}
        content_type = response.headers.get("content-type")
        if content_type:
            safe_headers["Content-Type"] = content_type
        return Response(response.content, status_code=response.status_code, headers=safe_headers)

    return app


app = create_app(
    os.environ.get("BLINK_API_TOKEN", ""),
    os.environ.get("API_SERVER_KEY", ""),
    os.environ.get("HERMES_ORIGIN", "http://127.0.0.1:8642"),
    g2_wait_seconds=float(os.environ.get("EVEN_G2_WAIT_SECONDS", "22")),
    g2_poll_seconds=float(os.environ.get("EVEN_G2_POLL_SECONDS", "0.25")),
)
