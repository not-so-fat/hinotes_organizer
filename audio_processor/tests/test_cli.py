"""CLI contract: flags, JSON/markdown output, --id-only, --check-key, errors.

All AssemblyAI transport and all ffprobe/ffmpeg calls are mocked — this suite
is fully offline.
"""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
from pathlib import Path

import pytest

from audio_processor import assemblyai as backend
from audio_processor import cli, media
from audio_processor.config import ENV_API_KEY

from helpers import (
    COMPLETED_TRANSCRIPT,
    PLAIN_TEXT_TRANSCRIPT,
    FakeTransport,
    ffprobe_result,
    ok_result,
    write_media,
)


@pytest.fixture(autouse=True)
def isolated_env(monkeypatch, tmp_path):
    """No real key, no real HOME config, no real subprocess/network."""
    monkeypatch.delenv(ENV_API_KEY, raising=False)
    monkeypatch.delenv("AUDIO_TRANSCRIBE_CONFIG", raising=False)
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path / "home"))
    monkeypatch.setattr(backend.time, "sleep", lambda *_: None)
    return tmp_path


def _patch_media(monkeypatch, probe=None, extract=False):
    probe = probe if probe is not None else ffprobe_result()

    def fake_run(cmd, **kwargs):
        if cmd[0] == "ffprobe":
            return probe
        if cmd[0] == "ffmpeg":
            assert "-map" in cmd and "0:a:0" in cmd
            dest = Path(cmd[-1])
            dest.write_bytes(b"extracted-wav-bytes")
            return ok_result(cmd)
        raise AssertionError(f"unexpected command {cmd[0]}")

    monkeypatch.setattr(media.subprocess, "run", fake_run)


def _patch_api(monkeypatch, transport=None):
    transport = transport if transport is not None else FakeTransport()
    monkeypatch.setattr(backend.requests, "post", transport.post)
    monkeypatch.setattr(backend.requests, "get", transport.get)
    return transport


def _run_cli(monkeypatch, capsys, *argv):
    monkeypatch.setattr("sys.argv", ["audio-transcribe", *argv])
    code = cli.main(list(argv))
    out = capsys.readouterr()
    return code, out.out, out.err


def test_json_contract_defaults(monkeypatch, capsys, tmp_path):
    """Default run emits the documented JSON fields on stdout."""
    monkeypatch.setenv(ENV_API_KEY, "key-1")
    _patch_media(monkeypatch)
    transport = _patch_api(monkeypatch)
    audio = write_media(tmp_path / "meeting.mp3")

    code, out, err = _run_cli(monkeypatch, capsys, str(audio))

    assert code == 0
    payload = json.loads(out)
    assert payload["stable_id"] == hashlib.sha256(b"fake-audio-bytes").hexdigest()
    assert payload["title"] == "meeting"
    assert payload["timestamp"].endswith("+00:00")  # UTC ISO 8601 mtime
    assert payload["duration"] == pytest.approx(12.5)
    assert payload["speakers"] == ["Speaker 1", "Speaker 2"]
    assert "# Raw Transcript" in payload["body"]
    assert "[00:00] Speaker 1: Hello everyone." in payload["body"]
    # Omitted --language means auto-detection.
    create = next(p for p in transport.posts if p["url"].endswith("/transcript"))
    assert create["json"].get("language_detection") is True
    assert "language_code" not in create["json"]


def test_language_flag_disables_detection(monkeypatch, capsys, tmp_path):
    monkeypatch.setenv(ENV_API_KEY, "key-1")
    _patch_media(monkeypatch)
    transport = _patch_api(monkeypatch)
    audio = write_media(tmp_path / "a.mp3")

    code, _, _ = _run_cli(monkeypatch, capsys, str(audio), "--language", "ja")
    assert code == 0
    create = next(p for p in transport.posts if p["url"].endswith("/transcript"))
    assert create["json"]["language_code"] == "ja"
    assert "language_detection" not in create["json"]


def test_speakers_flag_passed_through(monkeypatch, capsys, tmp_path):
    monkeypatch.setenv(ENV_API_KEY, "key-1")
    _patch_media(monkeypatch)
    transport = _patch_api(monkeypatch)
    audio = write_media(tmp_path / "a.mp3")

    code, _, _ = _run_cli(monkeypatch, capsys, str(audio), "--speakers", "3")
    assert code == 0
    create = next(p for p in transport.posts if p["url"].endswith("/transcript"))
    assert create["json"]["speakers_expected"] == 3


@pytest.mark.parametrize("bad", ["0", "-2", "many"])
def test_speakers_must_be_positive(monkeypatch, capsys, tmp_path, bad):
    monkeypatch.setenv(ENV_API_KEY, "key-1")
    audio = write_media(tmp_path / "a.mp3")
    with pytest.raises(SystemExit) as excinfo:
        _run_cli(monkeypatch, capsys, str(audio), "--speakers", bad)
    assert excinfo.value.code != 0
    out = capsys.readouterr()
    assert out.out == ""


def test_format_markdown_matches_json_body(monkeypatch, capsys, tmp_path):
    monkeypatch.setenv(ENV_API_KEY, "key-1")
    _patch_media(monkeypatch)
    _patch_api(monkeypatch)
    audio = write_media(tmp_path / "a.mp3")

    code_json, out_json, _ = _run_cli(monkeypatch, capsys, str(audio))
    code_md, out_md, _ = _run_cli(
        monkeypatch, capsys, str(audio), "--format", "markdown"
    )
    assert code_json == 0 and code_md == 0
    assert out_md == json.loads(out_json)["body"]
    assert out_md.startswith("---\n")
    assert "\n# Raw Transcript\n" in out_md


def test_video_extracts_first_audio_stream(monkeypatch, capsys, tmp_path):
    """Mocked MP4: ffprobe sees video+audio, ffmpeg extracts, ID hashes that."""
    monkeypatch.setenv(ENV_API_KEY, "key-1")
    _patch_media(monkeypatch, probe=ffprobe_result(video=True))
    transport = _patch_api(monkeypatch)
    video = write_media(tmp_path / "clip.mp4", b"fake-video-bytes")

    code, out, _ = _run_cli(monkeypatch, capsys, str(video))

    assert code == 0
    payload = json.loads(out)
    assert payload["stable_id"] == hashlib.sha256(b"extracted-wav-bytes").hexdigest()
    assert payload["title"] == "clip"
    assert transport.calls > 0


def test_renamed_copies_keep_same_id(monkeypatch, capsys, tmp_path):
    monkeypatch.setenv(ENV_API_KEY, "key-1")
    _patch_media(monkeypatch)
    _patch_api(monkeypatch)
    first = write_media(tmp_path / "one.mp3")
    second = write_media(tmp_path / "two.mp3")  # same bytes, new name

    _, out1, _ = _run_cli(monkeypatch, capsys, str(first))
    _, out2, _ = _run_cli(monkeypatch, capsys, str(second))
    assert json.loads(out1)["stable_id"] == json.loads(out2)["stable_id"]
    assert json.loads(out1)["title"] != json.loads(out2)["title"]


def test_id_only_matches_transcribe_without_api_call(monkeypatch, capsys, tmp_path):
    """--id-only prints the same hash with no key configured and no transport."""
    _patch_media(monkeypatch)

    def _boom(*args, **kwargs):
        raise AssertionError("no API call expected")

    monkeypatch.setattr(backend.requests, "post", _boom)
    monkeypatch.setattr(backend.requests, "get", _boom)
    audio = write_media(tmp_path / "a.mp3")

    code, out, _ = _run_cli(monkeypatch, capsys, str(audio), "--id-only")
    assert code == 0
    expected = hashlib.sha256(b"fake-audio-bytes").hexdigest()
    assert out.strip() == expected

    # Same hash as the full JSON path.
    monkeypatch.setenv(ENV_API_KEY, "key-1")
    _patch_api(monkeypatch)
    code, out_json, _ = _run_cli(monkeypatch, capsys, str(audio))
    assert code == 0
    assert json.loads(out_json)["stable_id"] == expected


def test_check_key_reports_source(monkeypatch, capsys, tmp_path):
    code, out, _ = _run_cli(
        monkeypatch, capsys, "--check-key", "--config", str(tmp_path / "none.yaml")
    )
    assert code != 0 and "No AssemblyAI API key" in _.strip()

    monkeypatch.setenv(ENV_API_KEY, "key-1")
    code, out, _ = _run_cli(monkeypatch, capsys, "--check-key")
    assert code == 0 and ENV_API_KEY in out


def test_check_key_env_wins_over_malformed_config(monkeypatch, capsys, tmp_path):
    """--check-key reports the env credential despite a malformed config."""
    bad = tmp_path / "bad.yaml"
    bad.write_text("secrets: [unclosed\n")
    monkeypatch.setenv(ENV_API_KEY, "key-1")
    code, out, err = _run_cli(
        monkeypatch, capsys, "--check-key", "--config", str(bad)
    )
    assert code == 0
    assert ENV_API_KEY in out
    assert err == ""


def test_check_key_rejects_file(monkeypatch, capsys, tmp_path):
    audio = write_media(tmp_path / "a.mp3")
    with pytest.raises(SystemExit) as excinfo:
        _run_cli(monkeypatch, capsys, str(audio), "--check-key")
    assert excinfo.value.code != 0


def test_config_file_key_and_settings(monkeypatch, capsys, tmp_path):
    """--config supplies key + language detection settings + speakers."""
    cfg = tmp_path / "cfg.yaml"
    cfg.write_text(
        "transcription:\n"
        "  language_detection_options:\n"
        '    expected_languages: ["en", "ja"]\n'
        "    fallback_language: en\n"
        "  language_confidence_threshold: 0.7\n"
        "  speakers_expected: 2\n"
        "secrets:\n"
        '  assemblyai_api_key: "file-key"\n'
    )
    _patch_media(monkeypatch)
    transport = _patch_api(monkeypatch)
    audio = write_media(tmp_path / "a.mp3")

    code, out, _ = _run_cli(
        monkeypatch, capsys, str(audio), "--config", str(cfg)
    )
    assert code == 0
    create = next(p for p in transport.posts if p["url"].endswith("/transcript"))
    assert create["json"]["language_detection_options"] == {
        "expected_languages": ["en", "ja"],
        "fallback_language": "en",
    }
    assert create["json"]["language_confidence_threshold"] == 0.7
    assert create["json"]["speakers_expected"] == 2
    assert create["headers"]["authorization"] == "file-key"


def test_missing_media_is_actionable(monkeypatch, capsys, tmp_path):
    monkeypatch.setenv(ENV_API_KEY, "key-1")
    code, out, err = _run_cli(
        monkeypatch, capsys, str(tmp_path / "gone.mp3")
    )
    assert code != 0
    assert out == ""
    assert "not found" in err and "gone.mp3" in err


def test_no_audio_stream_fails_without_stdout(monkeypatch, capsys, tmp_path):
    monkeypatch.setenv(ENV_API_KEY, "key-1")
    _patch_media(monkeypatch, probe=ffprobe_result(audio=False, video=True))
    _patch_api(monkeypatch)
    video = write_media(tmp_path / "silent.mp4")

    code, out, err = _run_cli(monkeypatch, capsys, str(video))
    assert code != 0
    assert out == ""
    assert "No audio stream" in err


def test_missing_key_fails_without_stdout(monkeypatch, capsys, tmp_path):
    _patch_media(monkeypatch)
    _patch_api(monkeypatch)
    audio = write_media(tmp_path / "a.mp3")

    code, out, err = _run_cli(
        monkeypatch, capsys, str(audio), "--config", str(tmp_path / "none.yaml")
    )
    assert code != 0
    assert out == ""
    assert "No AssemblyAI API key" in err and ENV_API_KEY in err


def test_api_failure_fails_without_stdout(monkeypatch, capsys, tmp_path):
    monkeypatch.setenv(ENV_API_KEY, "key-1")
    _patch_media(monkeypatch)
    transport = FakeTransport(
        poll_statuses=[{"status": "error", "error": "bad audio"}]
    )
    _patch_api(monkeypatch, transport)
    audio = write_media(tmp_path / "a.mp3")

    code, out, err = _run_cli(monkeypatch, capsys, str(audio))
    assert code != 0
    assert out == ""
    assert "Transcription failed" in err and "bad audio" in err


def test_plain_text_fallback_when_no_diarization(monkeypatch, capsys, tmp_path):
    monkeypatch.setenv(ENV_API_KEY, "key-1")
    _patch_media(monkeypatch)
    _patch_api(monkeypatch, FakeTransport(transcript=PLAIN_TEXT_TRANSCRIPT))
    audio = write_media(tmp_path / "a.mp3")

    code, out, _ = _run_cli(monkeypatch, capsys, str(audio))
    assert code == 0
    payload = json.loads(out)
    assert "Just one voice, no diarization." in payload["body"]
    assert "Speaker 1" not in payload["body"]
    assert payload["speakers"] == ["Speaker 1"]
    assert payload["duration"] == pytest.approx(12.5)  # probed duration wins


def test_api_duration_used_when_probe_has_none(monkeypatch, capsys, tmp_path):
    monkeypatch.setenv(ENV_API_KEY, "key-1")
    _patch_media(monkeypatch, probe=ffprobe_result(duration="N/A"))
    _patch_api(monkeypatch, FakeTransport(transcript=PLAIN_TEXT_TRANSCRIPT))
    audio = write_media(tmp_path / "a.mp3")

    code, out, _ = _run_cli(monkeypatch, capsys, str(audio))
    assert code == 0
    assert json.loads(out)["duration"] == pytest.approx(5.0)


def test_ffmpeg_missing_is_actionable(monkeypatch, capsys, tmp_path):
    monkeypatch.setenv(ENV_API_KEY, "key-1")

    def _missing(cmd, **kwargs):
        raise FileNotFoundError("ffprobe")

    monkeypatch.setattr(media.subprocess, "run", _missing)
    _patch_api(monkeypatch)
    audio = write_media(tmp_path / "a.mp3")

    code, out, err = _run_cli(monkeypatch, capsys, str(audio))
    assert code != 0
    assert out == ""
    assert "ffmpeg" in err and "apt install" in err
