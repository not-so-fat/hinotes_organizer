# audio-transcribe

Standalone CLI: transcribe any audio/video file with AssemblyAI speaker
labels. No HiDock hardware, USB, or Node needed. Works on Linux and macOS.

The HiDock organizer in the parent repo reuses this same backend through a
thin adapter, so one AssemblyAI implementation serves both.

## Prerequisites

- Python 3.10+
- ffmpeg with ffprobe (video audio extraction, stream probing, duration):
  - Ubuntu/Debian: `sudo apt install ffmpeg`
  - macOS: `brew install ffmpeg`
- An [AssemblyAI API key](https://www.assemblyai.com/dashboard)

## Install

```bash
uv tool install 'git+https://github.com/not-so-fat/hinotes_organizer.git@main#subdirectory=audio_processor'
```

Or from a clone with pip:

```bash
git clone https://github.com/not-so-fat/hinotes_organizer.git
pip install ./hinotes_organizer/audio_processor
```

Verify:

```bash
audio-transcribe --help
```

## API key

Key precedence: `ASSEMBLYAI_API_KEY` first, then YAML
`secrets.assemblyai_api_key`. Config path precedence: `--config`, then
`AUDIO_TRANSCRIBE_CONFIG`, otherwise
`~/.config/audio-transcribe/config.yaml`.

```bash
export ASSEMBLYAI_API_KEY="your-key-here"
audio-transcribe --check-key
```

Or write `~/.config/audio-transcribe/config.yaml`:

```yaml
secrets:
  assemblyai_api_key: "your-key-here"

transcription:
  # Optional: constrain auto-detection for mixed-language meetings.
  language_detection_options:
    expected_languages: ["en", "ja"]
    fallback_language: en
  language_confidence_threshold: 0.7
  # speakers_expected: 2
```

The organizer's `config.yaml` uses the same keys and works as-is:

```bash
audio-transcribe --config /path/to/hinotes_organizer/config.yaml meeting.mp3
```

## Usage

```bash
audio-transcribe meeting.mp3                    # JSON transcript to stdout
audio-transcribe talk.mp4 --format markdown     # markdown to stdout
audio-transcribe interview.m4a --language en --speakers 2
audio-transcribe episode.mp3 --config ./my-config.yaml
audio-transcribe clip.mp4 --id-only             # content hash only, no API call
```

- Omitted `--language` uses AssemblyAI auto-detection (constrained by the
  config detection options when set). `--speakers` must be positive.
- Video inputs get their first audio stream extracted via
  `ffmpeg -map 0:a:0`; audio-only files are uploaded as-is.

### JSON output (default)

| Field | Meaning |
|---|---|
| `stable_id` | Lowercase hex SHA-256 of the uploaded bytes (see below) |
| `title` | Input file stem |
| `timestamp` | UTC ISO 8601 file modification time |
| `duration` | Seconds (probed, else API value) or `null` |
| `speakers` | Ordered unique speaker labels |
| `body` | Transcript markdown (same as `--format markdown`) |

`stable_id` hashes the exact bytes sent to AssemblyAI: the input file's
bytes for audio-only inputs, or the extracted first-audio-stream WAV bytes
for video inputs. Renamed copies of the same media share one ID.

### Markdown output

YAML frontmatter (`title`, `date`, `timestamp`, `source`, `stable_id`,
`duration_seconds` when known), then a `# Raw Transcript` heading followed
by one `[MM:SS] Speaker N: text` line per segment. When diarization is
absent, the plain transcript text follows the heading instead.

## Errors

Missing file, no audio stream, missing ffmpeg, missing key, or API failure
exits `1` with an actionable stderr message and empty stdout. CLI usage
errors (missing FILE, bad `--speakers`) exit `2`.

## Development

From the repo root, with the package importable:

```bash
PYTHONPATH=audio_processor/src python3 -m pytest -q audio_processor/tests
```

The suite mocks all AssemblyAI transport and all ffmpeg calls (fully
offline). CI runs
`uv run --no-project --with ./audio_processor --with pytest pytest -q audio_processor/tests tests`.
