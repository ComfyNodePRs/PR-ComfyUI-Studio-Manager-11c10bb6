"""One search order for downloads, model checks and speech synthesis."""

import json
from pathlib import Path

from ..storage.weights import is_model_weight

ENGINES = json.loads(
    Path(__file__).with_name("packages.json").read_text(encoding="utf-8")
)
PACKAGES = {key: spec for spec in ENGINES.values() for key in spec["models"]}


def _complete(directory, key):
    return all(
        any(is_model_weight(directory / name) for name in group)
        for group in PACKAGES[key]["required_files"]
    )


def resolve_package(folder_paths, key):
    if key not in PACKAGES:
        raise ValueError("Select a supported voice model.")
    paths = folder_paths.folder_names_and_paths.get("TTS", ([],))[0]
    roots = [Path(path) for path in paths] + [Path(folder_paths.models_dir) / "TTS"]
    candidates = [root / key for root in dict.fromkeys(roots)]
    # Prefer complete packages. Otherwise repair an existing copy before creating one.
    for directory in candidates:
        if _complete(directory, key):
            return directory, True
    return next((path for path in candidates if path.is_dir()), candidates[0]), False
