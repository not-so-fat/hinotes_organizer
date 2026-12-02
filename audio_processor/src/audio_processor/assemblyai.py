"""AssemblyAI transcription backend: upload/create/poll protocol + parsing.

Moved here from the HiDock organizer so both the standalone
``audio-transcribe`` CLI and the organizer pipeline share one backend.
Network behavior is unchanged: fixed request timeouts and bounded polling.
"""

from __future__ import annotations

import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import requests

from audio_processor.segments import Segment

ASSEMBLYAI_BASE = "https://api.assemblyai.com/v2"
DEFAULT_SPEECH_MODELS = ["universal-2"]
UPLOAD_TIMEOUT_SEC = 600
REQUEST_TIMEOUT_SEC = 60
POLL_INTERVAL_SEC = 3
MAX_WAIT_SEC = 7200


def log(msg: str) -> None:
    print(msg, file=sys.stderr, flush=True)


def normalize_speaker_label(raw: str) -> str:
    """Map AssemblyAI speaker tags (``A``/``B``/``SPEAKER_00``/...) to labels."""
    speaker = (raw or "").strip()
    if not speaker:
        return "Speaker 1"
    if speaker.startswith("Speaker "):
        return speaker
    if len(speaker) == 1 and speaker.isalpha():
        return f"Speaker {ord(speaker.upper()) - ord('A') + 1}"
    if speaker.startswith("SPEAKER_"):
        num = speaker.removeprefix("SPEAKER_").lstrip("0") or "0"
        return f"Speaker {int(num) + 1}"
    return f"Speaker {speaker}"


@dataclass(frozen=True)
class AssemblyAIResult:
    """Normalized transcription output."""

    segments: list[Segment]
    duration_seconds: float | None = None
    diarized: bool = True


def parse_transcript_response(data: dict[str, Any]) -> AssemblyAIResult:
    """Parse a completed AssemblyAI transcript payload.

    Uses ``utterances`` when diarization is present, otherwise falls back to
    the plain ``text`` field as a single ``Speaker 1`` segment (``diarized``
    is False in that case).
    """
    segments: list[Segment] = []
    for row in data.get("utterances") or []:
        text = (row.get("text") or "").strip()
        if not text:
            continue
        segments.append(
            Segment(
                start=float(row["start"]) / 1000.0,
                end=float(row["end"]) / 1000.0,
                speaker=normalize_speaker_label(str(row.get("speaker") or "A")),
                text=text,
            ),
        )

    diarized = bool(segments)
    if not segments and data.get("text"):
        duration_raw = float(data.get("audio_duration") or 0)
        segments.append(
            Segment(
                start=0.0,
                end=duration_raw,
                speaker="Speaker 1",
                text=str(data["text"]).strip(),
            ),
        )

    duration_raw = data.get("audio_duration")
    duration = float(duration_raw) if duration_raw is not None else None

    if segments:
        max_end = max(seg.end for seg in segments)
        if duration is None or duration + 1 < max_end:
            duration = max_end

    return AssemblyAIResult(
        segments=segments, duration_seconds=duration, diarized=diarized
    )


def _raise_for_status(response: requests.Response, *, context: str) -> None:
    try:
        response.raise_for_status()
    except requests.HTTPError as exc:
        detail = response.text.strip()
        if detail:
            raise RuntimeError(
                f"AssemblyAI {context} failed ({response.status_code}): {detail}"
            ) from exc
        raise RuntimeError(
            f"AssemblyAI {context} failed ({response.status_code})"
        ) from exc


class AssemblyAITranscriber:
    """Cloud transcription via AssemblyAI (transcript + speaker diarization)."""

    def __init__(
        self,
        api_key: str,
        *,
        language: str | None = None,
        language_detection_expected_languages: list[str] | None = None,
        language_detection_fallback_language: str | None = None,
        language_confidence_threshold: float | None = None,
        speakers_expected: int | None = None,
    ) -> None:
        if speakers_expected is not None and speakers_expected < 1:
            raise ValueError(
                f"speakers_expected must be positive, got {speakers_expected}."
            )
        self._api_key = api_key
        self._language = (language or "").strip() or None
        self._language_detection_expected_languages = (
            language_detection_expected_languages
        )
        self._language_detection_fallback_language = (
            language_detection_fallback_language
        )
        self._language_confidence_threshold = language_confidence_threshold
        self._speakers_expected = speakers_expected
        self._headers = {"authorization": api_key}

    def transcribe_file(self, audio_path: Path) -> AssemblyAIResult:
        """Upload audio, create a transcript, poll to completion, parse."""
        log(f"  AssemblyAI: uploading {audio_path.name}...")
        upload_url = self._upload(audio_path)
        transcript_id = self._create_transcript(upload_url)
        log(f"  AssemblyAI: transcribing (id {transcript_id})...")
        data = self._poll(transcript_id)
        detected = data.get("language_code")
        confidence = data.get("language_confidence")
        if detected is not None:
            if confidence is not None:
                log(
                    f"  AssemblyAI: detected language={detected} "
                    f"confidence={confidence}"
                )
            else:
                log(f"  AssemblyAI: detected language={detected}")
        result = self._parse_response(data)
        log(f"  AssemblyAI: done — {len(result.segments)} segment(s)")
        return result

    def _upload(self, audio_path: Path) -> str:
        with audio_path.open("rb") as handle:
            response = requests.post(
                f"{ASSEMBLYAI_BASE}/upload",
                headers=self._headers,
                data=handle,
                timeout=UPLOAD_TIMEOUT_SEC,
            )
        _raise_for_status(response, context="upload")
        return response.json()["upload_url"]

    def _create_transcript(self, upload_url: str) -> str:
        body: dict[str, Any] = {
            "audio_url": upload_url,
            "speech_models": list(DEFAULT_SPEECH_MODELS),
            "speaker_labels": True,
        }
        if self._language:
            body["language_code"] = self._language
        else:
            body["language_detection"] = True
            if self._language_detection_expected_languages:
                options: dict[str, Any] = {
                    "expected_languages": self._language_detection_expected_languages,
                }
                if self._language_detection_fallback_language:
                    options["fallback_language"] = (
                        self._language_detection_fallback_language
                    )
                body["language_detection_options"] = options
        if self._language_confidence_threshold is not None:
            body["language_confidence_threshold"] = (
                self._language_confidence_threshold
            )
        if self._speakers_expected is not None:
            body["speakers_expected"] = self._speakers_expected

        response = requests.post(
            f"{ASSEMBLYAI_BASE}/transcript",
            headers={**self._headers, "content-type": "application/json"},
            json=body,
            timeout=REQUEST_TIMEOUT_SEC,
        )
        _raise_for_status(response, context="transcript create")
        return response.json()["id"]

    def _poll(self, transcript_id: str) -> dict[str, Any]:
        started = time.time()
        while True:
            response = requests.get(
                f"{ASSEMBLYAI_BASE}/transcript/{transcript_id}",
                headers=self._headers,
                timeout=REQUEST_TIMEOUT_SEC,
            )
            _raise_for_status(response, context="transcript poll")
            data = response.json()
            status = data.get("status")
            if status == "completed":
                return data
            if status == "error":
                raise RuntimeError(data.get("error") or "AssemblyAI transcription failed")
            if time.time() - started > MAX_WAIT_SEC:
                raise TimeoutError(
                    f"AssemblyAI transcription timed out after {MAX_WAIT_SEC}s",
                )
            time.sleep(POLL_INTERVAL_SEC)

    def _parse_response(self, data: dict[str, Any]) -> AssemblyAIResult:
        return parse_transcript_response(data)
