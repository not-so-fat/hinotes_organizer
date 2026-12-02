"""Media probing and audio extraction via ffprobe/ffmpeg.

Video inputs are normalized by extracting the first audio stream; audio-only
inputs are uploaded as-is. ``stable_id`` is the lowercase hex SHA-256 of the
exact bytes that would be uploaded (the input file's bytes for audio-only
inputs, or the extracted first-audio-stream WAV bytes for video inputs), so
renamed copies of the same media share one ID.
"""

from __future__ import annotations

import hashlib
import json
import subprocess
from dataclasses import dataclass
from pathlib import Path

FFPROBE_TIMEOUT_SEC = 60
FFMPEG_TIMEOUT_SEC = 1800

INSTALL_HINT = (
    "ffmpeg (with ffprobe) is required: "
    "Ubuntu/Debian `sudo apt install ffmpeg`, macOS `brew install ffmpeg`."
)


class MediaError(RuntimeError):
    """A media file cannot be prepared for transcription."""


class NoAudioError(MediaError):
    """The media file contains no audio stream."""


class FFmpegMissingError(MediaError):
    """ffprobe/ffmpeg is not installed."""


@dataclass(frozen=True)
class MediaProbe:
    has_audio: bool
    has_video: bool
    duration_seconds: float | None


@dataclass(frozen=True)
class PreparedAudio:
    """Audio ready to upload: path to hash/upload plus probed duration."""

    upload_path: Path
    duration_seconds: float | None
    temp_path: Path | None = None


def compute_stable_id(audio_path: Path) -> str:
    """Lowercase hex SHA-256 over the prepared upload bytes (see module docs)."""
    digest = hashlib.sha256()
    with audio_path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def probe_media(path: Path) -> MediaProbe:
    """Return stream presence and duration via ffprobe."""
    try:
        proc = subprocess.run(
            [
                "ffprobe",
                "-v",
                "error",
                "-print_format",
                "json",
                "-show_streams",
                "-show_format",
                str(path),
            ],
            capture_output=True,
            text=True,
            timeout=FFPROBE_TIMEOUT_SEC,
        )
    except FileNotFoundError as exc:
        raise FFmpegMissingError(f"ffprobe not found. {INSTALL_HINT}") from exc
    except subprocess.TimeoutExpired as exc:
        raise MediaError(f"ffprobe timed out reading {path}.") from exc
    if proc.returncode != 0:
        detail = (proc.stderr or "").strip().splitlines()
        hint = f": {detail[-1]}" if detail else ""
        raise MediaError(
            f"Cannot read media file {path}{hint} "
            "(unsupported or corrupt file?)"
        )
    try:
        data = json.loads(proc.stdout or "{}")
    except json.JSONDecodeError as exc:
        raise MediaError(f"Cannot parse ffprobe output for {path}.") from exc

    streams = data.get("streams") or []
    has_audio = any(s.get("codec_type") == "audio" for s in streams)
    has_video = any(s.get("codec_type") == "video" for s in streams)
    duration = _parse_duration(data, streams)
    return MediaProbe(
        has_audio=has_audio, has_video=has_video, duration_seconds=duration
    )


def _parse_duration(data: dict, streams: list[dict]) -> float | None:
    candidates: list[object] = [data.get("format", {}).get("duration")]
    candidates.extend(s.get("duration") for s in streams if s.get("codec_type") == "audio")
    for raw in candidates:
        if raw is None:
            continue
        try:
            value = float(raw)
        except (TypeError, ValueError):
            continue
        if value > 0:
            return value
    return None


def extract_first_audio_stream(source: Path, dest: Path) -> None:
    """Extract the first audio stream of ``source`` to a WAV file at ``dest``."""
    try:
        proc = subprocess.run(
            [
                "ffmpeg",
                "-y",
                "-v",
                "error",
                "-i",
                str(source),
                "-map",
                "0:a:0",
                "-c:a",
                "pcm_s16le",
                str(dest),
            ],
            capture_output=True,
            text=True,
            timeout=FFMPEG_TIMEOUT_SEC,
        )
    except FileNotFoundError as exc:
        raise FFmpegMissingError(f"ffmpeg not found. {INSTALL_HINT}") from exc
    except subprocess.TimeoutExpired as exc:
        raise MediaError(
            f"ffmpeg timed out extracting audio from {source} "
            f"after {FFMPEG_TIMEOUT_SEC}s."
        ) from exc
    if proc.returncode != 0 or not dest.exists():
        detail = (proc.stderr or "").strip().splitlines()
        hint = f": {detail[-1]}" if detail else ""
        raise MediaError(f"ffmpeg could not extract audio from {source}{hint}")


def prepare_audio(source: Path, *, temp_dir: Path) -> PreparedAudio:
    """Probe ``source`` and return the audio bytes to upload.

    Audio-only inputs are used as-is; video inputs get their first audio
    stream extracted to a temp WAV under ``temp_dir``. Raises
    :class:`NoAudioError` when the file has no audio stream.
    """
    probe = probe_media(source)
    if not probe.has_audio:
        raise NoAudioError(
            f"No audio stream found in {source}. "
            "Transcription needs an audio or video file with an audio track."
        )
    if not probe.has_video:
        return PreparedAudio(
            upload_path=source, duration_seconds=probe.duration_seconds
        )
    dest = temp_dir / f"{source.stem}-audio.wav"
    extract_first_audio_stream(source, dest)
    return PreparedAudio(
        upload_path=dest,
        duration_seconds=probe.duration_seconds,
        temp_path=dest,
    )
