"""AssemblyAI transcriber: thin adapter over the shared backend.

The upload/create/poll protocol and response parsing live in the standalone
``audio-transcribe`` distribution (``audio_processor/``) so the CLI and this
organizer pipeline use the same backend. This module only maps organizer
config in and organizer segments out; all config options, defaults, and error
messages are preserved.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from hidock.config import Config
from hidock.markdown import TranscriptSegment
from hidock.transcribers.base import Transcriber, TranscriptionResult

_INSTALL_HINT = (
    "The AssemblyAI backend requires the 'audio-transcribe' package. "
    "Install it with: pip install -e ./audio_processor "
    "(or re-run ./scripts/setup.sh)."
)

_REEXPORTED = (
    "ASSEMBLYAI_BASE",
    "DEFAULT_SPEECH_MODELS",
    "POLL_INTERVAL_SEC",
    "MAX_WAIT_SEC",
)


def __getattr__(name: str) -> Any:
    if name in _REEXPORTED:
        try:
            import audio_processor.assemblyai as backend
        except ImportError as exc:
            raise RuntimeError(_INSTALL_HINT) from exc
        return getattr(backend, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def _backend_class() -> type:
    try:
        from audio_processor.assemblyai import (
            AssemblyAITranscriber as BackendTranscriber,
        )
    except ImportError as exc:
        raise RuntimeError(_INSTALL_HINT) from exc
    return BackendTranscriber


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
        backend_cls = _backend_class()
        self._backend = backend_cls(
            api_key,
            language=language,
            language_detection_expected_languages=(
                language_detection_expected_languages
            ),
            language_detection_fallback_language=(
                language_detection_fallback_language
            ),
            language_confidence_threshold=language_confidence_threshold,
        )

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
        result = self._backend.transcribe_file(Path(audio_path))
        return TranscriptionResult(
            segments=[
                TranscriptSegment(
                    start=seg.start,
                    end=seg.end,
                    speaker=seg.speaker,
                    text=seg.text,
                )
                for seg in result.segments
            ],
            duration_seconds=result.duration_seconds,
        )
