"""Standalone CLI configuration: API key and transcription settings.

Key precedence: ``ASSEMBLYAI_API_KEY`` first, then YAML
``secrets.assemblyai_api_key``. Config path precedence: ``--config``, then
``AUDIO_TRANSCRIBE_CONFIG``, otherwise
``~/.config/audio-transcribe/config.yaml``. The organizer's ``config.yaml``
uses the same ``transcription.*`` / ``secrets.*`` keys and works as-is via
``--config``.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

ENV_API_KEY = "ASSEMBLYAI_API_KEY"
ENV_CONFIG = "AUDIO_TRANSCRIBE_CONFIG"


class ConfigError(RuntimeError):
    """A config file cannot be read or parsed."""


@dataclass(frozen=True)
class ApiKeyResolution:
    key: str | None
    source: str  # "environment" | "config" | "missing"
    config_path: Path


@dataclass(frozen=True)
class TranscribeSettings:
    language: str | None = None
    language_detection_expected_languages: list[str] | None = None
    language_detection_fallback_language: str | None = None
    language_confidence_threshold: float | None = None
    speakers_expected: int | None = None


def default_config_path() -> Path:
    return Path.home() / ".config" / "audio-transcribe" / "config.yaml"


def resolve_config_path(explicit: str | Path | None) -> Path:
    """Resolve the config path: explicit > env > default."""
    if explicit:
        return Path(explicit).expanduser()
    env_path = (os.environ.get(ENV_CONFIG) or "").strip()
    if env_path:
        return Path(env_path).expanduser()
    return default_config_path()


def _read_yaml(path: Path) -> dict[str, Any]:
    try:
        text = path.read_text(encoding="utf-8")
    except UnicodeDecodeError as exc:
        raise ConfigError(
            f"{path} is not valid UTF-8 ({exc.reason}). Re-save it as UTF-8."
        ) from exc
    try:
        data = yaml.safe_load(text) or {}
    except yaml.YAMLError as exc:
        raise ConfigError(f"Cannot parse {path}: {exc}") from exc
    if not isinstance(data, dict):
        raise ConfigError(f"Cannot parse {path}: expected a YAML mapping.")
    return data


def load_raw_config(explicit: str | Path | None) -> tuple[dict[str, Any], Path]:
    """Return ``(config_mapping, resolved_path)``; missing file means ``{}``."""
    path = resolve_config_path(explicit)
    if not path.exists():
        return {}, path
    return _read_yaml(path), path


def load_api_key(explicit: str | Path | None = None) -> ApiKeyResolution:
    """Resolve the AssemblyAI API key without any network access.

    ``ASSEMBLYAI_API_KEY`` wins over YAML: when it is set, return it
    without reading or parsing any config file, so a malformed config
    cannot break the environment credential (notably ``--check-key``).
    """
    env_key = (os.environ.get(ENV_API_KEY) or "").strip()
    path = resolve_config_path(explicit)
    if env_key:
        return ApiKeyResolution(key=env_key, source="environment", config_path=path)
    if not path.exists():
        raw: dict[str, Any] = {}
    else:
        raw = _read_yaml(path)
    secrets = raw.get("secrets") or {}
    file_key = str(secrets.get("assemblyai_api_key") or "").strip()
    if file_key:
        return ApiKeyResolution(key=file_key, source="config", config_path=path)
    return ApiKeyResolution(key=None, source="missing", config_path=path)


def _expected_languages(transcription: dict[str, Any]) -> list[str] | None:
    options = transcription.get("language_detection_options") or {}
    raw = options.get("expected_languages") or transcription.get(
        "language_detection_expected_languages"
    )
    if not raw:
        return None
    return [str(code).strip() for code in raw if str(code).strip()]


def _fallback_language(transcription: dict[str, Any]) -> str | None:
    options = transcription.get("language_detection_options") or {}
    raw = options.get("fallback_language") or transcription.get(
        "language_detection_fallback_language"
    )
    if raw is None:
        return None
    return str(raw).strip() or None


def load_settings(explicit: str | Path | None = None) -> TranscribeSettings:
    """Load transcription settings (language detection, speakers) from config."""
    raw, _ = load_raw_config(explicit)
    transcription = raw.get("transcription") or {}
    language = transcription.get("language")
    language = str(language).strip() or None if language is not None else None
    threshold = transcription.get("language_confidence_threshold")
    speakers = transcription.get("speakers_expected")
    if speakers is not None:
        try:
            speakers = int(speakers)
        except (TypeError, ValueError) as exc:
            raise ConfigError(
                "transcription.speakers_expected must be a positive integer, "
                f"got {speakers!r}."
            ) from exc
        if speakers < 1:
            raise ConfigError(
                "transcription.speakers_expected must be a positive integer, "
                f"got {speakers!r}."
            )
    return TranscribeSettings(
        language=language,
        language_detection_expected_languages=_expected_languages(transcription),
        language_detection_fallback_language=_fallback_language(transcription),
        language_confidence_threshold=threshold,
        speakers_expected=speakers,
    )
