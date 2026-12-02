"""Standalone audio/video transcription via AssemblyAI.

This distribution has no dependency on the HiDock organizer, Node, or USB:
it transcribes ordinary media files through ``ffmpeg`` + the AssemblyAI API.
The organizer reuses this same backend through a thin adapter
(``hidock/transcribers/assemblyai.py``).
"""

__version__ = "0.1.0"
