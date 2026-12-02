"""Shared fakes: ffprobe/ffmpeg subprocess results and AssemblyAI payloads."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

COMPLETED_TRANSCRIPT = {
    "id": "tx-1",
    "status": "completed",
    "text": "Hello everyone. Thanks for joining.",
    "audio_duration": 12.5,
    "language_code": "en",
    "language_confidence": 0.99,
    "utterances": [
        {"speaker": "A", "start": 0, "end": 3000, "text": "Hello everyone."},
        {"speaker": "B", "start": 3000, "end": 6000, "text": "Thanks for joining."},
    ],
}

PLAIN_TEXT_TRANSCRIPT = {
    "id": "tx-2",
    "status": "completed",
    "text": "Just one voice, no diarization.",
    "audio_duration": 5.0,
    "utterances": [],
}


def ffprobe_result(
    *,
    audio: bool = True,
    video: bool = False,
    duration: str | None = "12.5",
    returncode: int = 0,
    stderr: str = "",
) -> subprocess.CompletedProcess:
    streams = []
    if audio:
        streams.append({"codec_type": "audio", "duration": duration})
    if video:
        streams.append({"codec_type": "video"})
    payload = {"streams": streams, "format": {"duration": duration}}
    return subprocess.CompletedProcess(
        args=["ffprobe"],
        returncode=returncode,
        stdout=json.dumps(payload),
        stderr=stderr,
    )


def ok_result(args=("ffmpeg",)) -> subprocess.CompletedProcess:
    return subprocess.CompletedProcess(
        args=list(args), returncode=0, stdout="", stderr=""
    )


class FakeTransport:
    """Mock for requests.post/get covering upload -> create -> poll."""

    def __init__(
        self,
        transcript: dict | None = None,
        *,
        poll_statuses: list[dict] | None = None,
    ) -> None:
        self.transcript = transcript if transcript is not None else COMPLETED_TRANSCRIPT
        self.poll_statuses = poll_statuses
        self.posts: list[dict] = []
        self.gets: list[str] = []
        self.calls = 0

    def _response(self, payload: dict, status: int = 200):
        import requests

        response = requests.Response()
        response.status_code = status
        response._content = json.dumps(payload).encode()
        response.headers["content-type"] = "application/json"
        response.url = "https://api.assemblyai.com/v2/fake"
        return response

    def post(self, url, **kwargs):
        self.calls += 1
        self.posts.append({"url": url, **kwargs})
        if url.endswith("/upload"):
            return self._response({"upload_url": "https://cdn.example/audio.mp3"})
        if url.endswith("/transcript"):
            return self._response({"id": "tx-1"})
        raise AssertionError(f"unexpected POST {url}")

    def get(self, url, **kwargs):
        self.calls += 1
        self.gets.append(url)
        if self.poll_statuses is not None:
            payload = self.poll_statuses.pop(0)
            return self._response(payload)
        return self._response(self.transcript)


def write_media(path: Path, content: bytes = b"fake-audio-bytes") -> Path:
    path.write_bytes(content)
    return path
