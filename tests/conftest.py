"""Organizer pipeline tests: config/state fixtures and pipeline loader.

Everything here is offline: the Node/USB sync helpers and the AssemblyAI
transport are always mocked.
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[1]

sys.path.insert(0, str(REPO_ROOT))

from hidock.config import load_config  # noqa: E402
from hidock.markdown import TranscriptSegment  # noqa: E402
from hidock.state import FileRecord, PipelineState, save_state  # noqa: E402
from hidock.transcribers.base import Transcriber, TranscriptionResult  # noqa: E402

DEVICE_FILE = "2026Jan15-103000-Rec12.hda"
SIGNATURE = "abcdef1234567890"


def load_pipeline():
    """Import scripts/pipeline.py as a module (it has no package)."""
    name = "organizer_pipeline_under_test"
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(
        name, REPO_ROOT / "scripts" / "pipeline.py"
    )
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


class FakeTranscriber(Transcriber):
    def __init__(self, segments=None, duration=65.0, error=None):
        self._segments = segments if segments is not None else [
            TranscriptSegment(start=0.0, end=5.0, speaker="Speaker 1", text="Hello."),
            TranscriptSegment(start=5.0, end=9.5, speaker="Speaker 2", text="Hi back."),
        ]
        self._duration = duration
        self._error = error
        self.calls: list[Path] = []

    @classmethod
    def from_config(cls, config):
        raise NotImplementedError("tests inject the fake directly")

    @property
    def name(self):
        return "fake"

    def transcribe(self, audio_path, *, reuse_cache=False):
        self.calls.append(Path(audio_path))
        if self._error is not None:
            raise self._error
        return TranscriptionResult(
            segments=list(self._segments), duration_seconds=self._duration
        )


def write_config(tmp_path: Path, **overrides) -> Path:
    out_dir = tmp_path / "out"
    cache_dir = tmp_path / "cache"
    state_file = tmp_path / "state" / "pipeline.json"
    text = (
        f"output:\n  dir: {out_dir}\n"
        f"audio:\n  cache_dir: {cache_dir}\n"
        f"state_file: {state_file}\n"
        "markdown:\n  save_segments_json: true\n"
        "secrets:\n  assemblyai_api_key: test-key\n"
    )
    for key, value in overrides.items():
        text += f"{key}: {value}\n"
    path = tmp_path / "config.yaml"
    path.write_text(text)
    return path


def seed_pending(tmp_path: Path, config_path: Path) -> tuple[Path, Path]:
    """Write a cached MP3 + pending state record; return (audio, state_file)."""
    config = load_config(config_path)
    audio = config.audio.cache_dir / DEVICE_FILE.replace(".hda", ".mp3")
    audio.parent.mkdir(parents=True, exist_ok=True)
    audio.write_bytes(b"fake-mp3-bytes")
    save_state(
        config.state_file,
        PipelineState(
            files={
                SIGNATURE: FileRecord(
                    signature=SIGNATURE,
                    device_file=DEVICE_FILE,
                    recorded_at="2026-01-15T10:30:00+00:00",
                    downloaded_at="2026-01-15T11:00:00+00:00",
                    audio_path=str(audio),
                )
            }
        ),
    )
    return audio, config.state_file


@pytest.fixture
def pipeline(monkeypatch):
    """Pipeline module with local duration probing stubbed for determinism."""
    module = load_pipeline()
    monkeypatch.setattr(module, "probe_audio_duration_seconds", lambda path: None)
    return module
