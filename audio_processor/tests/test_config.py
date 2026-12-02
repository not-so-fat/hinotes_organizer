"""Config: key precedence, config path resolution, settings parsing."""

from __future__ import annotations

from pathlib import Path

import pytest

from audio_processor.config import (
    ENV_API_KEY,
    ENV_CONFIG,
    ConfigError,
    default_config_path,
    load_api_key,
    load_settings,
    resolve_config_path,
)


@pytest.fixture(autouse=True)
def clean_env(monkeypatch, tmp_path):
    monkeypatch.delenv(ENV_API_KEY, raising=False)
    monkeypatch.delenv(ENV_CONFIG, raising=False)
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: tmp_path / "home"))
    return tmp_path


def _write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    return path


def test_env_key_wins_over_config(monkeypatch, tmp_path):
    cfg = _write(
        tmp_path / "c.yaml", 'secrets:\n  assemblyai_api_key: "file-key"\n'
    )
    monkeypatch.setenv(ENV_API_KEY, "env-key")
    resolution = load_api_key(str(cfg))
    assert (resolution.key, resolution.source) == ("env-key", "environment")


def test_config_key_used_when_env_missing(tmp_path):
    cfg = _write(
        tmp_path / "c.yaml", 'secrets:\n  assemblyai_api_key: "file-key"\n'
    )
    resolution = load_api_key(str(cfg))
    assert (resolution.key, resolution.source) == ("file-key", "config")


def test_missing_key_reports_resolved_path(tmp_path):
    resolution = load_api_key(str(tmp_path / "absent.yaml"))
    assert resolution.key is None
    assert resolution.source == "missing"
    assert resolution.config_path == tmp_path / "absent.yaml"


def test_config_path_precedence(monkeypatch, tmp_path):
    env_cfg = _write(tmp_path / "env.yaml", "secrets: {}\n")
    monkeypatch.setenv(ENV_CONFIG, str(env_cfg))
    assert resolve_config_path(None) == env_cfg
    explicit = tmp_path / "explicit.yaml"
    assert resolve_config_path(str(explicit)) == explicit


def test_default_config_path_is_xdg_home(tmp_path):
    assert default_config_path() == (
        tmp_path / "home" / ".config" / "audio-transcribe" / "config.yaml"
    )


def test_default_config_used_when_present(tmp_path):
    _write(
        default_config_path(), 'secrets:\n  assemblyai_api_key: "home-key"\n'
    )
    assert load_api_key(None).key == "home-key"


def test_malformed_config_is_actionable(tmp_path):
    cfg = _write(tmp_path / "bad.yaml", "secrets: [unclosed\n")
    with pytest.raises(ConfigError, match="Cannot parse"):
        load_api_key(str(cfg))


def test_env_key_ignores_malformed_config(monkeypatch, tmp_path):
    """A valid env key wins without parsing YAML (offline --check-key)."""
    cfg = _write(tmp_path / "bad.yaml", "secrets: [unclosed\n")
    monkeypatch.setenv(ENV_API_KEY, "env-key")
    resolution = load_api_key(str(cfg))
    assert (resolution.key, resolution.source) == ("env-key", "environment")
    assert resolution.config_path == cfg


def test_env_key_ignores_non_mapping_config(monkeypatch, tmp_path):
    cfg = _write(tmp_path / "bad.yaml", "- just\n- a\n- list\n")
    monkeypatch.setenv(ENV_API_KEY, "env-key")
    resolution = load_api_key(str(cfg))
    assert (resolution.key, resolution.source) == ("env-key", "environment")


def test_settings_parse_detection_options(tmp_path):
    cfg = _write(
        tmp_path / "c.yaml",
        "transcription:\n"
        "  language_detection_options:\n"
        '    expected_languages: ["en", "ja"]\n'
        "    fallback_language: en\n"
        "  language_confidence_threshold: 0.7\n"
        "  speakers_expected: 4\n",
    )
    settings = load_settings(str(cfg))
    assert settings.language is None
    assert settings.language_detection_expected_languages == ["en", "ja"]
    assert settings.language_detection_fallback_language == "en"
    assert settings.language_confidence_threshold == 0.7
    assert settings.speakers_expected == 4


def test_settings_defaults_when_config_missing(tmp_path):
    settings = load_settings(str(tmp_path / "absent.yaml"))
    assert settings.language is None
    assert settings.speakers_expected is None


def test_settings_reject_bad_speakers(tmp_path):
    cfg = _write(
        tmp_path / "c.yaml", "transcription:\n  speakers_expected: 0\n"
    )
    with pytest.raises(ConfigError, match="positive integer"):
        load_settings(str(cfg))
