"""Adapter: organizer AssemblyAI transcriber delegates to the shared backend."""

from __future__ import annotations

from pathlib import Path

import pytest

from hidock.config import load_config
from hidock.transcribers.assemblyai import AssemblyAITranscriber

from conftest import write_config


def _backend_settings(monkeypatch, tmp_path, config_text_extra=""):
    """Build via from_config while capturing the shared backend instance."""
    import audio_processor.assemblyai as backend_mod
    import hidock.transcribers.assemblyai as adapter

    instances = []
    real_cls = backend_mod.AssemblyAITranscriber

    class RecordingBackend(real_cls):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            instances.append(self)

    # Rebind the adapter's lazy import target.
    monkeypatch.setattr(adapter, "_backend_class", lambda: RecordingBackend)
    path = write_config(tmp_path)
    if config_text_extra:
        with path.open("a") as handle:
            handle.write(config_text_extra)
    transcriber = AssemblyAITranscriber.from_config(load_config(path))
    assert transcriber.name == "assemblyai"
    assert len(instances) == 1
    return instances[0]


def test_from_config_defaults_to_autodetect(monkeypatch, tmp_path):
    backend = _backend_settings(monkeypatch, tmp_path)
    assert backend._language is None
    assert backend._language_detection_expected_languages is None
    assert backend._speakers_expected is None
    assert backend._headers == {"authorization": "test-key"}


def test_from_config_preserves_language_detection_options(monkeypatch, tmp_path):
    backend = _backend_settings(
        monkeypatch,
        tmp_path,
        "transcription:\n"
        "  language_detection_options:\n"
        '    expected_languages: ["en", "ja"]\n'
        "    fallback_language: en\n"
        "  language_confidence_threshold: 0.7\n",
    )
    assert backend._language_detection_expected_languages == ["en", "ja"]
    assert backend._language_detection_fallback_language == "en"
    assert backend._language_confidence_threshold == 0.7


def test_from_config_preserves_explicit_language(monkeypatch, tmp_path):
    backend = _backend_settings(
        monkeypatch, tmp_path, "transcription:\n  language: ja\n"
    )
    assert backend._language == "ja"


def test_from_config_missing_key_message_preserved(tmp_path):
    path = write_config(tmp_path)
    path.write_text(
        path.read_text().replace('assemblyai_api_key: test-key', 'assemblyai_api_key: ""')
    )
    with pytest.raises(RuntimeError, match=r"assemblyai_api_key is not set"):
        AssemblyAITranscriber.from_config(load_config(path))


def test_transcribe_delegates_and_converts_segments(monkeypatch, tmp_path):
    """Adapter calls the shared backend and returns organizer segments."""
    import audio_processor.assemblyai as backend_mod
    from audio_processor.segments import Segment as BackendSegment

    calls = []

    def fake_transcribe(self, audio_path):
        calls.append(Path(audio_path))
        return backend_mod.AssemblyAIResult(
            segments=[
                BackendSegment(
                    start=1.0, end=2.0, speaker="Speaker 1", text="Hi."
                )
            ],
            duration_seconds=42.0,
            diarized=True,
        )

    monkeypatch.setattr(
        backend_mod.AssemblyAITranscriber, "transcribe_file", fake_transcribe
    )
    audio = tmp_path / "a.mp3"
    audio.write_bytes(b"x")
    result = AssemblyAITranscriber("k", language=None).transcribe(audio)

    assert calls == [audio]
    assert type(result.segments[0]).__module__ == "hidock.markdown"
    assert result.segments[0].text == "Hi."
    assert result.duration_seconds == pytest.approx(42.0)


def test_protocol_constants_reexported():
    import audio_processor.assemblyai as backend_mod
    import hidock.transcribers.assemblyai as adapter

    assert adapter.ASSEMBLYAI_BASE == backend_mod.ASSEMBLYAI_BASE
    assert adapter.MAX_WAIT_SEC == backend_mod.MAX_WAIT_SEC
    assert adapter.POLL_INTERVAL_SEC == backend_mod.POLL_INTERVAL_SEC
