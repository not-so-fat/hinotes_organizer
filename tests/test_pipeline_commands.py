"""Pipeline commands: sync|transcribe|run preserved with mocked USB sync."""

from __future__ import annotations

import json

from hidock.config import load_config

from conftest import FakeTranscriber, seed_pending, write_config


def _args(pipeline, *argv):
    return pipeline.build_parser().parse_args(list(argv))


def test_sync_transcribe_run_preserved(pipeline, monkeypatch, tmp_path, capsys):
    config_path = write_config(tmp_path)
    seed_pending(tmp_path, config_path)  # cached MP3 waiting
    sync_calls = []
    fake = FakeTranscriber()

    def fake_sync(config, include_wip=None, limit=None):
        sync_calls.append({"limit": limit})
        return {"downloaded_count": 0, "downloaded": []}

    monkeypatch.setattr(pipeline, "run_node_sync", fake_sync)
    monkeypatch.setattr(pipeline, "get_transcriber", lambda config: fake)
    monkeypatch.setattr(pipeline, "run_node_delete", lambda config, name: None)

    pipeline.cmd_sync(_args(pipeline, "--config", str(config_path), "sync"))
    out = capsys.readouterr()
    assert json.loads(out.out)["downloaded_count"] == 0
    assert len(sync_calls) == 1

    pipeline.cmd_transcribe(
        _args(pipeline, "--config", str(config_path), "transcribe")
    )
    assert len(fake.calls) == 1

    pipeline.cmd_run(_args(pipeline, "--config", str(config_path), "run"))
    assert len(sync_calls) == 2  # run = sync phase + transcribe phase


def test_run_continues_with_cached_audio(pipeline, monkeypatch, tmp_path, capsys):
    config_path = write_config(tmp_path)
    seed_pending(tmp_path, config_path)
    fake = FakeTranscriber()
    monkeypatch.setattr(
        pipeline,
        "run_node_sync",
        lambda config, include_wip=None, limit=None: {"downloaded_count": 0},
    )
    monkeypatch.setattr(pipeline, "get_transcriber", lambda config: fake)
    monkeypatch.setattr(pipeline, "run_node_delete", lambda config, name: None)

    pipeline.cmd_run(_args(pipeline, "--config", str(config_path), "run"))

    assert len(fake.calls) == 1  # cached audio still transcribed
    err = capsys.readouterr().err
    assert "continuing with cached audio" in err


def test_config_defaults_preserved(tmp_path):
    """Provider falls back to assemblyai; delete-after-transcribe stays on."""
    minimal = tmp_path / "minimal.yaml"
    minimal.write_text(
        f"output:\n  dir: {tmp_path}/out\n"
        "secrets:\n  assemblyai_api_key: k\n"
    )
    config = load_config(minimal)
    assert config.transcription.provider == "assemblyai"
    assert config.sync.delete_after_transcribe is True
    assert config.transcription.language is None
