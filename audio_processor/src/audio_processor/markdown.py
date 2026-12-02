"""Markdown rendering for the standalone CLI.

Output is a YAML-frontmatter document with a ``# Raw Transcript`` heading.
Diarized transcripts render one ``[MM:SS] Speaker N: text`` line per segment;
when diarization is absent the plain transcript text follows the heading.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml

from audio_processor.segments import Segment

SOURCE = "audio-transcribe"


def format_elapsed(seconds: float) -> str:
    """Format an elapsed offset as ``[MM:SS]`` (or ``[H:MM:SS]`` past 1h)."""
    total = max(0, int(seconds))
    hours, remainder = divmod(total, 3600)
    minutes, secs = divmod(remainder, 60)
    if hours:
        return f"[{hours}:{minutes:02d}:{secs:02d}]"
    return f"[{minutes:02d}:{secs:02d}]"


def render_markdown(
    *,
    title: str,
    date_slash: str,
    timestamp_iso: str,
    duration_seconds: float | None,
    stable_id: str,
    segments: list[Segment],
    diarized: bool,
    source: str = SOURCE,
) -> str:
    """Render the full transcript markdown document."""
    front_matter: dict[str, Any] = {
        "title": title,
        "date": date_slash,
        "timestamp": timestamp_iso,
        "source": source,
        "stable_id": stable_id,
    }
    if duration_seconds is not None:
        front_matter["duration_seconds"] = round(duration_seconds, 1)

    yaml_block = yaml.safe_dump(
        front_matter, sort_keys=False, allow_unicode=True
    ).strip()
    lines = ["---", yaml_block, "---", "", "# Raw Transcript", ""]

    texts = [(seg, seg.text.strip()) for seg in segments]
    texts = [(seg, text) for seg, text in texts if text]
    if diarized:
        for seg, text in texts:
            lines.append(f"{format_elapsed(seg.start)} {seg.speaker}: {text}")
    else:
        for _, text in texts:
            lines.append(text)
            lines.append("")

    if diarized or not texts:
        return "\n".join(lines) + "\n"
    return "\n".join(lines).rstrip() + "\n"


def write_markdown_file(path: Path, document: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(document, encoding="utf-8")
