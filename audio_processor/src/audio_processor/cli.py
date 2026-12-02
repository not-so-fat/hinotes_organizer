"""``audio-transcribe`` command line interface.

``audio-transcribe FILE [--language CODE] [--speakers N] [--config PATH]
[--format json|markdown]`` prints one transcript document to stdout (JSON by
default). ``--id-only`` prints the content hash without any API call and
``--check-key`` checks credential presence without a FILE. All failures exit
nonzero with an actionable stderr message and no transcript on stdout.
"""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

import requests

from audio_processor.assemblyai import AssemblyAITranscriber
from audio_processor.config import (
    ENV_API_KEY,
    ConfigError,
    load_api_key,
    load_settings,
)
from audio_processor.markdown import render_markdown
from audio_processor.media import (
    MediaError,
    compute_stable_id,
    prepare_audio,
)
from audio_processor.segments import ordered_speakers

EXIT_RUNTIME_ERROR = 1
EXIT_USAGE_ERROR = 2


def positive_int(value: str) -> int:
    try:
        number = int(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(
            f"--speakers must be a positive integer, got {value!r}."
        ) from exc
    if number < 1:
        raise argparse.ArgumentTypeError(
            f"--speakers must be a positive integer, got {value!r}."
        )
    return number


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="audio-transcribe",
        description=(
            "Transcribe an audio/video file with AssemblyAI speaker labels. "
            "Video inputs get their first audio stream extracted via ffmpeg."
        ),
    )
    parser.add_argument(
        "file",
        nargs="?",
        help="Audio/video file to transcribe (omit only with --check-key).",
    )
    parser.add_argument(
        "--language",
        metavar="CODE",
        default=None,
        help="BCP-47 language code (e.g. en). Omitted: auto-detection.",
    )
    parser.add_argument(
        "--speakers",
        metavar="N",
        type=positive_int,
        default=None,
        help="Expected speaker count (positive integer).",
    )
    parser.add_argument(
        "--config",
        metavar="PATH",
        default=None,
        help=(
            "Config YAML path (overrides AUDIO_TRANSCRIBE_CONFIG; default "
            "~/.config/audio-transcribe/config.yaml)."
        ),
    )
    parser.add_argument(
        "--format",
        choices=["json", "markdown"],
        default="json",
        help="Output format on stdout (default: json).",
    )
    parser.add_argument(
        "--id-only",
        action="store_true",
        help="Print only the stable content hash; no API call.",
    )
    parser.add_argument(
        "--check-key",
        action="store_true",
        help="Check AssemblyAI credential presence (no FILE, offline).",
    )
    return parser


def _fail(message: str) -> int:
    print(f"audio-transcribe: {message}", file=sys.stderr)
    return EXIT_RUNTIME_ERROR


def _missing_key_message(config_path: Path) -> str:
    return (
        "No AssemblyAI API key found. Set "
        f"{ENV_API_KEY} or add secrets.assemblyai_api_key to {config_path}."
    )


def _cmd_check_key(config_arg: str | None) -> int:
    try:
        resolution = load_api_key(config_arg)
    except ConfigError as exc:
        return _fail(str(exc))
    if resolution.key:
        where = (
            ENV_API_KEY
            if resolution.source == "environment"
            else str(resolution.config_path)
        )
        print(f"AssemblyAI API key found ({where}).")
        return 0
    return _fail(_missing_key_message(resolution.config_path))


def _file_metadata(path: Path) -> tuple[str, str, str]:
    stat = path.stat()
    moment = datetime.fromtimestamp(stat.st_mtime, tz=timezone.utc)
    return path.stem, moment.isoformat(), moment.strftime("%Y/%m/%d")


def _cmd_id_only(media_path: Path) -> int:
    try:
        with tempfile.TemporaryDirectory(prefix="audio-transcribe-") as tmp:
            prepared = prepare_audio(media_path, temp_dir=Path(tmp))
            print(compute_stable_id(prepared.upload_path))
    except MediaError as exc:
        return _fail(str(exc))
    except OSError as exc:
        return _fail(f"Cannot read {media_path}: {exc.strerror or exc}.")
    return 0


def _cmd_transcribe(
    media_path: Path,
    *,
    language_arg: str | None,
    speakers_arg: int | None,
    config_arg: str | None,
    output_format: str,
) -> int:
    try:
        settings = load_settings(config_arg)
    except ConfigError as exc:
        return _fail(str(exc))
    try:
        resolution = load_api_key(config_arg)
    except ConfigError as exc:
        return _fail(str(exc))
    if not resolution.key:
        return _fail(_missing_key_message(resolution.config_path))

    language = (language_arg or "").strip() or settings.language
    speakers = speakers_arg if speakers_arg is not None else settings.speakers_expected

    transcriber = AssemblyAITranscriber(
        resolution.key,
        language=language,
        language_detection_expected_languages=(
            settings.language_detection_expected_languages
        ),
        language_detection_fallback_language=(
            settings.language_detection_fallback_language
        ),
        language_confidence_threshold=settings.language_confidence_threshold,
        speakers_expected=speakers,
    )

    try:
        with tempfile.TemporaryDirectory(prefix="audio-transcribe-") as tmp:
            prepared = prepare_audio(media_path, temp_dir=Path(tmp))
            stable_id = compute_stable_id(prepared.upload_path)
            result = transcriber.transcribe_file(prepared.upload_path)
    except MediaError as exc:
        return _fail(str(exc))
    except (RuntimeError, TimeoutError, requests.RequestException) as exc:
        return _fail(f"Transcription failed: {exc}")
    except OSError as exc:
        return _fail(f"Cannot read {media_path}: {exc.strerror or exc}.")

    duration = prepared.duration_seconds
    if duration is None:
        duration = result.duration_seconds
    title, timestamp_iso, date_slash = _file_metadata(media_path)
    body = render_markdown(
        title=title,
        date_slash=date_slash,
        timestamp_iso=timestamp_iso,
        duration_seconds=duration,
        stable_id=stable_id,
        segments=result.segments,
        diarized=result.diarized,
    )

    if output_format == "markdown":
        sys.stdout.write(body)
        return 0
    payload = {
        "stable_id": stable_id,
        "title": title,
        "timestamp": timestamp_iso,
        "duration": duration,
        "speakers": ordered_speakers(result.segments),
        "body": body,
    }
    sys.stdout.write(json.dumps(payload, indent=2, ensure_ascii=False) + "\n")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.check_key:
        if args.file is not None:
            parser.error("--check-key does not take a FILE.")
        if args.id_only:
            parser.error("--check-key cannot be combined with --id-only.")
        return _cmd_check_key(args.config)

    if args.file is None:
        parser.error("FILE is required (or use --check-key).")

    media_path = Path(args.file)
    if not media_path.exists():
        return _fail(
            f"Media file not found: {media_path}. Check the path and retry."
        )
    if not media_path.is_file():
        return _fail(f"Not a file: {media_path}.")

    if args.id_only:
        return _cmd_id_only(media_path)
    return _cmd_transcribe(
        media_path,
        language_arg=args.language,
        speakers_arg=args.speakers,
        config_arg=args.config,
        output_format=args.format,
    )


if __name__ == "__main__":
    raise SystemExit(main())
