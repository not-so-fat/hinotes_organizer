"""Media probing, audio extraction, and stable-ID hashing (ffmpeg mocked)."""

from __future__ import annotations

import hashlib
import subprocess
from pathlib import Path

import pytest

from audio_processor import media
from audio_processor.media import (
    FFmpegMissingError,
    MediaError,
    NoAudioError,
    compute_stable_id,
    extract_first_audio_stream,
    prepare_audio,
    probe_media,
)

from conftest import ffprobe_result, ok_result, write_media


def _run_script(monkeypatch, script):
    calls = []

    def fake_run(cmd, **kwargs):
        calls.append(cmd)
        action = script.pop(0)
        if isinstance(action, Exception):
            raise action
        if cmd[0] == "ffmpeg":
            Path(cmd[-1]).write_bytes(b"extracted")
        return action

    monkeypatch.setattr(media.subprocess, "run", fake_run)
    return calls


def test_probe_audio_only(tmp_path, monkeypatch):
    _run_script(monkeypatch, [ffprobe_result(duration="7.25")])
    probe = probe_media(write_media(tmp_path / "a.mp3"))
    assert (probe.has_audio, probe.has_video, probe.duration_seconds) == (
        True,
        False,
        pytest.approx(7.25),
    )


def test_probe_video_with_audio(tmp_path, monkeypatch):
    _run_script(monkeypatch, [ffprobe_result(video=True, duration="60")])
    probe = probe_media(write_media(tmp_path / "v.mp4"))
    assert (probe.has_audio, probe.has_video) == (True, True)


def test_probe_missing_duration_is_none(tmp_path, monkeypatch):
    _run_script(monkeypatch, [ffprobe_result(duration="N/A")])
    assert probe_media(write_media(tmp_path / "a.mp3")).duration_seconds is None


def test_probe_failure_is_actionable(tmp_path, monkeypatch):
    _run_script(
        monkeypatch,
        [ffprobe_result(returncode=1, stderr="moov atom not found")],
    )
    with pytest.raises(MediaError, match="moov atom not found"):
        probe_media(write_media(tmp_path / "a.mp4"))


def test_probe_without_ffprobe(tmp_path, monkeypatch):
    _run_script(monkeypatch, [FileNotFoundError("ffprobe")])
    with pytest.raises(FFmpegMissingError, match="brew install ffmpeg"):
        probe_media(write_media(tmp_path / "a.mp3"))


def test_prepare_audio_only_uses_file_as_is(tmp_path, monkeypatch):
    calls = _run_script(monkeypatch, [ffprobe_result()])
    audio = write_media(tmp_path / "a.mp3")
    prepared = prepare_audio(audio, temp_dir=tmp_path)
    assert prepared.upload_path == audio
    assert prepared.temp_path is None
    assert all(cmd[0] == "ffprobe" for cmd in calls)  # no ffmpeg call


def test_prepare_video_extracts_first_audio_stream(tmp_path, monkeypatch):
    calls = _run_script(
        monkeypatch, [ffprobe_result(video=True), ok_result(("ffmpeg",))]
    )
    prepared = prepare_audio(write_media(tmp_path / "v.mp4"), temp_dir=tmp_path)
    assert prepared.upload_path.name == "v-audio.wav"
    assert prepared.temp_path == prepared.upload_path
    ffmpeg_cmd = next(cmd for cmd in calls if cmd[0] == "ffmpeg")
    assert ffmpeg_cmd[ffmpeg_cmd.index("-map") + 1] == "0:a:0"


def test_prepare_without_audio_raises(tmp_path, monkeypatch):
    _run_script(monkeypatch, [ffprobe_result(audio=False, video=True)])
    with pytest.raises(NoAudioError, match="No audio stream"):
        prepare_audio(write_media(tmp_path / "silent.mp4"), temp_dir=tmp_path)


def test_extract_failure_is_actionable(tmp_path, monkeypatch):
    bad = subprocess.CompletedProcess(
        args=["ffmpeg"], returncode=1, stdout="", stderr="Invalid data"
    )
    _run_script(monkeypatch, [ffprobe_result(video=True), bad])
    with pytest.raises(MediaError, match="Invalid data"):
        prepare_audio(write_media(tmp_path / "v.mp4"), temp_dir=tmp_path)


def test_extract_first_audio_stream_invocation(tmp_path, monkeypatch):
    calls = _run_script(monkeypatch, [ok_result(("ffmpeg",))])
    src = write_media(tmp_path / "v.mp4")
    extract_first_audio_stream(src, tmp_path / "out.wav")
    assert calls[0][:6] == ["ffmpeg", "-y", "-v", "error", "-i", str(src)]


def test_stable_id_is_content_hash(tmp_path):
    audio = write_media(tmp_path / "a.mp3", b"bytes-123")
    assert compute_stable_id(audio) == hashlib.sha256(b"bytes-123").hexdigest()
    twin = write_media(tmp_path / "renamed.mp3", b"bytes-123")
    assert compute_stable_id(twin) == compute_stable_id(audio)
