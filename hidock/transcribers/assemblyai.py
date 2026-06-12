from __future__ import annotations

import time
from pathlib import Path

import requests

from hidock.config import Config
from hidock.markdown import TranscriptSegment
from hidock.transcribers.base import Transcriber, TranscriptionResult
from hidock.transcribers.util import log, normalize_speaker_label

ASSEMBLYAI_BASE = "https://api.assemblyai.com/v2"
DEFAULT_SPEECH_MODELS = ["universal-2"]
POLL_INTERVAL_SEC = 3
MAX_WAIT_SEC = 7200


def _raise_for_status(response: requests.Response, *, context: str) -> None:
    try:
        response.raise_for_status()
    except requests.HTTPError as exc:
        detail = response.text.strip()
        if detail:
            raise RuntimeError(f"AssemblyAI {context} failed ({response.status_code}): {detail}") from exc
        raise RuntimeError(f"AssemblyAI {context} failed ({response.status_code})") from exc


class AssemblyAITranscriber(Transcriber):
    """Cloud transcription via AssemblyAI (transcript + speaker diarization)."""

    def __init__(
        self,
        api_key: str,
        *,
        language: str | None,
        language_detection_expected_languages: list[str] | None = None,
        language_detection_fallback_language: str | None = None,
        language_confidence_threshold: float | None = None,
    ) -> None:
        self._api_key = api_key
        self._language = language
        self._language_detection_expected_languages = language_detection_expected_languages
        self._language_detection_fallback_language = language_detection_fallback_language
        self._language_confidence_threshold = language_confidence_threshold
        self._headers = {"authorization": api_key}

    @classmethod
    def from_config(cls, config: Config) -> AssemblyAITranscriber:
        key = config.assemblyai_api_key()
        if not key:
            raise RuntimeError(
                "transcription.provider is assemblyai but secrets.assemblyai_api_key is not set.",
            )
        t = config.transcription
        return cls(
            api_key=key,
            language=t.language,
            language_detection_expected_languages=t.language_detection_expected_languages,
            language_detection_fallback_language=t.language_detection_fallback_language,
            language_confidence_threshold=t.language_confidence_threshold,
        )

    @property
    def name(self) -> str:
        return "assemblyai"

    def transcribe(self, audio_path: Path, *, reuse_cache: bool = False) -> TranscriptionResult:
        log(f"  AssemblyAI: uploading {audio_path.name}...")
        upload_url = self._upload(audio_path)
        transcript_id = self._create_transcript(upload_url)
        log(f"  AssemblyAI: transcribing (id {transcript_id})...")
        data = self._poll(transcript_id)
        detected = data.get("language_code")
        confidence = data.get("language_confidence")
        if detected is not None:
            if confidence is not None:
                log(f"  AssemblyAI: detected language={detected} confidence={confidence}")
            else:
                log(f"  AssemblyAI: detected language={detected}")
        segments, duration = self._parse_response(data)
        log(f"  AssemblyAI: done — {len(segments)} segment(s)")
        return TranscriptionResult(segments=segments, duration_seconds=duration)

    def _upload(self, audio_path: Path) -> str:
        with audio_path.open("rb") as handle:
            response = requests.post(
                f"{ASSEMBLYAI_BASE}/upload",
                headers=self._headers,
                data=handle,
                timeout=600,
            )
        response.raise_for_status()
        return response.json()["upload_url"]

    def _create_transcript(self, upload_url: str) -> str:
        body: dict[str, object] = {
            "audio_url": upload_url,
            "speech_models": DEFAULT_SPEECH_MODELS,
            "speaker_labels": True,
        }
        if self._language:
            body["language_code"] = self._language
        else:
            body["language_detection"] = True
            if self._language_detection_expected_languages:
                options: dict[str, object] = {
                    "expected_languages": self._language_detection_expected_languages,
                }
                if self._language_detection_fallback_language:
                    options["fallback_language"] = self._language_detection_fallback_language
                body["language_detection_options"] = options
        if self._language_confidence_threshold is not None:
            body["language_confidence_threshold"] = self._language_confidence_threshold

        response = requests.post(
            f"{ASSEMBLYAI_BASE}/transcript",
            headers={**self._headers, "content-type": "application/json"},
            json=body,
            timeout=60,
        )
        _raise_for_status(response, context="transcript create")
        return response.json()["id"]

    def _poll(self, transcript_id: str) -> dict:
        started = time.time()
        while True:
            response = requests.get(
                f"{ASSEMBLYAI_BASE}/transcript/{transcript_id}",
                headers=self._headers,
                timeout=60,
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

    def _parse_response(self, data: dict) -> tuple[list[TranscriptSegment], float | None]:
        segments: list[TranscriptSegment] = []
        for row in data.get("utterances") or []:
            text = (row.get("text") or "").strip()
            if not text:
                continue
            segments.append(
                TranscriptSegment(
                    start=float(row["start"]) / 1000.0,
                    end=float(row["end"]) / 1000.0,
                    speaker=normalize_speaker_label(str(row.get("speaker") or "A")),
                    text=text,
                ),
            )

        if not segments and data.get("text"):
            duration_raw = float(data.get("audio_duration") or 0)
            segments.append(
                TranscriptSegment(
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

        return segments, duration
