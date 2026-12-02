"""AssemblyAI backend: upload/create/poll transport and response parsing."""

from __future__ import annotations

import json

import pytest
import requests

from audio_processor import assemblyai as backend
from audio_processor.assemblyai import (
    AssemblyAITranscriber,
    normalize_speaker_label,
    parse_transcript_response,
)

from conftest import COMPLETED_TRANSCRIPT, FakeTransport, write_media


@pytest.fixture(autouse=True)
def no_sleep(monkeypatch):
    monkeypatch.setattr(backend.time, "sleep", lambda *_: None)


def _patch(monkeypatch, transport):
    monkeypatch.setattr(backend.requests, "post", transport.post)
    monkeypatch.setattr(backend.requests, "get", transport.get)
    return transport


def test_upload_create_poll_flow(tmp_path, monkeypatch):
    transport = _patch(monkeypatch, FakeTransport())
    audio = write_media(tmp_path / "a.mp3")

    result = AssemblyAITranscriber("k").transcribe_file(audio)

    urls = [p["url"] for p in transport.posts]
    assert urls[0].endswith("/upload")
    assert urls[1].endswith("/transcript")
    assert transport.gets and transport.gets[0].endswith("/transcript/tx-1")
    assert [(s.speaker, s.text) for s in result.segments] == [
        ("Speaker 1", "Hello everyone."),
        ("Speaker 2", "Thanks for joining."),
    ]
    assert result.segments[0].start == pytest.approx(0.0)
    assert result.segments[1].end == pytest.approx(6.0)
    assert result.duration_seconds == pytest.approx(12.5)
    assert result.diarized is True


def test_poll_retries_until_completed(tmp_path, monkeypatch):
    statuses = [
        {"status": "queued"},
        {"status": "processing"},
        dict(COMPLETED_TRANSCRIPT),
    ]
    transport = _patch(monkeypatch, FakeTransport(poll_statuses=statuses))
    result = AssemblyAITranscriber("k").transcribe_file(write_media(tmp_path / "a.mp3"))
    assert len(transport.gets) == 3
    assert len(result.segments) == 2


def test_poll_error_raises(tmp_path, monkeypatch):
    transport = _patch(
        monkeypatch, FakeTransport(poll_statuses=[{"status": "error", "error": "x"}])
    )
    with pytest.raises(RuntimeError, match="x"):
        AssemblyAITranscriber("k").transcribe_file(write_media(tmp_path / "a.mp3"))


def test_poll_timeout_is_bounded(tmp_path, monkeypatch):
    monkeypatch.setattr(backend, "MAX_WAIT_SEC", -1)  # expire immediately
    transport = _patch(
        monkeypatch, FakeTransport(poll_statuses=[{"status": "processing"}])
    )
    with pytest.raises(TimeoutError, match="timed out"):
        AssemblyAITranscriber("k").transcribe_file(write_media(tmp_path / "a.mp3"))


def test_create_failure_includes_detail(tmp_path, monkeypatch):
    transport = FakeTransport()

    def _post(url, **kwargs):
        if url.endswith("/transcript"):
            response = requests.Response()
            response.status_code = 400
            response._content = b"bad speech model"
            response.url = url
            return response
        return transport.post(url, **kwargs)

    monkeypatch.setattr(backend.requests, "post", _post)
    monkeypatch.setattr(backend.requests, "get", transport.get)
    with pytest.raises(RuntimeError, match=r"transcript create.*bad speech model"):
        AssemblyAITranscriber("k").transcribe_file(write_media(tmp_path / "a.mp3"))


def test_upload_failure_includes_detail(tmp_path, monkeypatch):
    def _post(url, **kwargs):
        response = requests.Response()
        response.status_code = 503
        response._content = b"upstream down"
        response.url = url
        return response

    monkeypatch.setattr(backend.requests, "post", _post)
    with pytest.raises(RuntimeError, match=r"upload.*upstream down"):
        AssemblyAITranscriber("k").transcribe_file(write_media(tmp_path / "a.mp3"))


def test_create_body_defaults_to_detection_with_options(monkeypatch):
    transport = _patch(monkeypatch, FakeTransport())
    AssemblyAITranscriber(
        "k",
        language_detection_expected_languages=["en", "ja"],
        language_detection_fallback_language="en",
        language_confidence_threshold=0.7,
    )._create_transcript("https://cdn.example/a")
    body = transport.posts[-1]["json"]
    assert body["language_detection"] is True
    assert body["language_detection_options"] == {
        "expected_languages": ["en", "ja"],
        "fallback_language": "en",
    }
    assert body["language_confidence_threshold"] == 0.7
    assert body["speech_models"] == ["universal-2"]
    assert body["speaker_labels"] is True


def test_create_body_explicit_language_skips_detection(monkeypatch):
    transport = _patch(monkeypatch, FakeTransport())
    AssemblyAITranscriber("k", language="en")._create_transcript("https://cdn/x")
    body = transport.posts[-1]["json"]
    assert body["language_code"] == "en"
    assert "language_detection" not in body


def test_speakers_expected_validated():
    with pytest.raises(ValueError, match="positive"):
        AssemblyAITranscriber("k", speakers_expected=0)


def test_parse_skips_empty_utterances_and_repairs_duration():
    data = {
        "utterances": [
            {"speaker": "A", "start": 0, "end": 10000, "text": "  "},
            {"speaker": "B", "start": 1000, "end": 9000, "text": "Hi."},
        ],
        "audio_duration": 2.0,  # shorter than content: repaired from segments
    }
    result = parse_transcript_response(data)
    assert [(s.speaker, s.text) for s in result.segments] == [("Speaker 2", "Hi.")]
    assert result.duration_seconds == pytest.approx(9.0)
    assert result.diarized is True


def test_parse_plain_text_fallback():
    result = parse_transcript_response(
        {"text": "Hello.", "audio_duration": 3.0, "utterances": []}
    )
    assert [(s.speaker, s.text) for s in result.segments] == [
        ("Speaker 1", "Hello.")
    ]
    assert result.segments[0].start == 0.0
    assert result.diarized is False


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("A", "Speaker 1"),
        ("b", "Speaker 2"),
        ("SPEAKER_00", "Speaker 1"),
        ("SPEAKER_03", "Speaker 4"),
        ("Speaker 2", "Speaker 2"),
        ("", "Speaker 1"),
    ],
)
def test_normalize_speaker_label(raw, expected):
    assert normalize_speaker_label(raw) == expected
