"""Pipeline transcription: cached MP3s, legacy output, success-gated delete."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
import yaml

from hidock.config import load_config
from hidock.state import load_state

from conftest import (
    DEVICE_FILE,
    SIGNATURE,
    FakeTranscriber,
    seed_pending,
    write_config,
)


def test_transcribe_pending_writes_legacy_markdown_and_sidecar(
    pipeline, monkeypatch, tmp_path
):
    config_path = write_config(tmp_path)
    audio, _ = seed_pending(tmp_path, config_path)
    config = load_config(config_path)
    fake = FakeTranscriber()
    monkeypatch.setattr(pipeline, "get_transcriber", lambda config: fake)
    deleted = []
    monkeypatch.setattr(
        pipeline, "run_node_delete", lambda config, name: deleted.append(name)
    )

    completed = pipeline.transcribe_pending(config)

    assert completed == 1
    assert fake.calls == [audio]
    md_files = list(config.transcript_dir.glob("*.md"))
    assert len(md_files) == 1
    text = md_files[0].read_text()
    # Legacy shape: frontmatter keys, heading, bare speaker lines (no timestamps).
    assert text.startswith("---\n")
    front = yaml.safe_load(text.split("---\n", 2)[1])
    assert front["title"] == "Recording Rec12"
    assert front["date"] == "2026/01/15"
    assert front["recorded_at"] == "2026-01-15T10:30:00"
    assert front["device_file"] == DEVICE_FILE
    assert front["signature"] == SIGNATURE
    assert front["source"] == "HiDock"
    assert front["duration_seconds"] == pytest.approx(65.0)
    assert front["segments_file"].endswith(".segments.json")
    assert "\n# Raw Transcript\n" in text
    assert "Speaker 1: Hello." in text
    assert "Speaker 2: Hi back." in text
    assert "[00:" not in text
    # Sidecar shape preserved.
    sidecar = json.loads(
        (config.transcript_dir / front["segments_file"]).read_text()
    )
    assert sidecar["device_file"] == DEVICE_FILE
    assert sidecar["signature"] == SIGNATURE
    assert sidecar["segments"][0] == {
        "start": 0.0,
        "end": 5.0,
        "speaker": "Speaker 1",
        "text": "Hello.",
    }
    # Success-gated: state marked and device copy deleted.
    rec = load_state(config.state_file).get(SIGNATURE)
    assert rec.markdown_path and Path(rec.markdown_path).exists()
    assert rec.segments_path and Path(rec.segments_path).exists()
    assert rec.transcribed_at
    assert deleted == [DEVICE_FILE]


def test_failure_retains_pending_entry(pipeline, monkeypatch, tmp_path):
    config_path = write_config(tmp_path)
    seed_pending(tmp_path, config_path)
    config = load_config(config_path)
    fake = FakeTranscriber(error=RuntimeError("API down"))
    monkeypatch.setattr(pipeline, "get_transcriber", lambda config: fake)
    deleted = []
    monkeypatch.setattr(
        pipeline, "run_node_delete", lambda config, name: deleted.append(name)
    )

    with pytest.raises(RuntimeError, match="API down"):
        pipeline.transcribe_pending(config)

    assert list(config.transcript_dir.glob("*.md")) == []
    rec = load_state(config.state_file).get(SIGNATURE)
    assert rec is not None and rec.markdown_path is None  # still pending
    assert rec.audio_path is not None
    assert deleted == []  # no delete without successful output


def test_no_segments_file_when_disabled(pipeline, monkeypatch, tmp_path):
    config_path = write_config(tmp_path)
    config_path.write_text(
        config_path.read_text().replace("save_segments_json: true", "save_segments_json: false")
    )
    seed_pending(tmp_path, config_path)
    config = load_config(config_path)
    monkeypatch.setattr(
        pipeline, "get_transcriber", lambda config: FakeTranscriber()
    )
    monkeypatch.setattr(pipeline, "run_node_delete", lambda config, name: None)

    assert pipeline.transcribe_pending(config) == 1
    assert list(config.transcript_dir.glob("*.segments.json")) == []
    text = next(config.transcript_dir.glob("*.md")).read_text()
    assert "segments_file" not in text
    rec = load_state(config.state_file).get(SIGNATURE)
    assert rec.markdown_path and rec.segments_path is None


def test_missing_audio_is_skipped_not_deleted(pipeline, monkeypatch, tmp_path):
    config_path = write_config(tmp_path)
    audio, _ = seed_pending(tmp_path, config_path)
    audio.unlink()
    config = load_config(config_path)
    fake = FakeTranscriber()
    monkeypatch.setattr(pipeline, "get_transcriber", lambda config: fake)
    deleted = []
    monkeypatch.setattr(
        pipeline, "run_node_delete", lambda config, name: deleted.append(name)
    )

    assert pipeline.transcribe_pending(config) == 0
    assert fake.calls == []
    assert deleted == []


def test_nothing_pending_is_clean(pipeline, monkeypatch, tmp_path, capsys):
    config_path = write_config(tmp_path)
    config = load_config(config_path)  # no seeded state
    monkeypatch.setattr(
        pipeline, "get_transcriber", lambda config: FakeTranscriber()
    )
    assert pipeline.transcribe_pending(config) == 0


def test_mocked_pipeline_uses_shared_backend(pipeline, monkeypatch, tmp_path):
    """Real adapter + mocked shared backend: one backend serves the pipeline."""
    import audio_processor.assemblyai as backend_mod
    from audio_processor.segments import Segment as BackendSegment

    config_path = write_config(tmp_path)
    audio, _ = seed_pending(tmp_path, config_path)
    config = load_config(config_path)
    calls = []

    def fake_transcribe_file(self, audio_path):
        calls.append(Path(audio_path))
        assert type(self).__module__ == "audio_processor.assemblyai"
        return backend_mod.AssemblyAIResult(
            segments=[
                BackendSegment(
                    start=0.0, end=3.0, speaker="Speaker 1", text="Shared."
                )
            ],
            duration_seconds=3.0,
            diarized=True,
        )

    monkeypatch.setattr(
        backend_mod.AssemblyAITranscriber, "transcribe_file", fake_transcribe_file
    )
    deleted = []
    monkeypatch.setattr(
        pipeline, "run_node_delete", lambda config, name: deleted.append(name)
    )

    assert pipeline.transcribe_pending(config) == 1  # real get_transcriber
    assert calls == [audio]
    text = next(config.transcript_dir.glob("*.md")).read_text()
    assert "Speaker 1: Shared." in text
    assert deleted == [DEVICE_FILE]
