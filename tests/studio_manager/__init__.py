"""Import plugin modules in tests without running the ComfyUI entry point."""

from pathlib import Path

__path__ = [str(Path(__file__).resolve().parents[2])]
