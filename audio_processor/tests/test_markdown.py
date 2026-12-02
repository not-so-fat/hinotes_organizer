"""Markdown rendering: frontmatter, headings, timestamps, plain-text fallback."""

from __future__ import annotations

import pytest
import yaml

from audio_processor.markdown import format_elapsed, render_markdown
from audio_processor.segments import Segment, ordered_speakers


def _doc(**overrides):
    params = {
        "title": "meeting",
        "date_slash": "2026/01/15",
        "timestamp_iso": "2026-01-15T10:30:00+00:00",
        "duration_seconds": 65.0,
        "stable_id": "abc123",
        "segments": [
            Segment(start=0.0, end=5.0, speaker="Speaker 1", text="Hello."),
            Segment(start=65.0, end=70.0, speaker="Speaker 2", text="Bye."),
        ],
        "diarized": True,
    }
    params.update(overrides)
    return render_markdown(**params)


def test_frontmatter_and_heading():
    doc = _doc()
    assert doc.startswith("---\n")
    front, _, _ = doc.split("---\n", 2)[1].partition("\n---\n")
    meta = yaml.safe_load(front)
    assert meta["title"] == "meeting"
    assert meta["date"] == "2026/01/15"
    assert meta["timestamp"] == "2026-01-15T10:30:00+00:00"
    assert meta["duration_seconds"] == 65.0
    assert meta["source"] == "audio-transcribe"
    assert meta["stable_id"] == "abc123"
    assert "\n# Raw Transcript\n" in doc


def test_diarized_lines_have_speaker_labels_and_elapsed_timestamps():
    doc = _doc()
    assert "[00:00] Speaker 1: Hello." in doc
    assert "[01:05] Speaker 2: Bye." in doc


def test_plain_text_fallback_without_diarization():
    doc = _doc(
        segments=[
            Segment(
                start=0.0,
                end=5.0,
                speaker="Speaker 1",
                text="Just one voice.",
            )
        ],
        diarized=False,
    )
    assert "\n# Raw Transcript\n" in doc
    assert "Just one voice." in doc
    assert "Speaker 1" not in doc
    assert "[00:00]" not in doc


def test_missing_duration_omitted_from_frontmatter():
    doc = _doc(duration_seconds=None)
    assert "duration_seconds" not in doc


def test_empty_segments_render_heading_only():
    doc = _doc(segments=[], diarized=True)
    assert doc.rstrip().endswith("# Raw Transcript")


@pytest.mark.parametrize(
    ("seconds", "expected"),
    [(0, "[00:00]"), (5.9, "[00:05]"), (65, "[01:05]"), (3723, "[1:02:03]")],
)
def test_format_elapsed(seconds, expected):
    assert format_elapsed(seconds) == expected


def test_ordered_speakers_first_appearance():
    segments = [
        Segment(start=0, end=1, speaker="Speaker 2", text="a"),
        Segment(start=1, end=2, speaker="Speaker 1", text="b"),
        Segment(start=2, end=3, speaker="Speaker 2", text="c"),
    ]
    assert ordered_speakers(segments) == ["Speaker 2", "Speaker 1"]
