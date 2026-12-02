from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass
class Segment:
    """One diarized utterance: speaker label, time range, and text."""

    start: float
    end: float
    speaker: str
    text: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "start": round(self.start, 3),
            "end": round(self.end, 3),
            "speaker": self.speaker,
            "text": self.text,
        }


def ordered_speakers(segments: list[Segment]) -> list[str]:
    """Ordered unique speaker labels, in first-appearance order."""
    seen: list[str] = []
    for seg in segments:
        if seg.speaker not in seen:
            seen.append(seg.speaker)
    return seen
