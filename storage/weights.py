"""Validate downloaded model files and indexed weights before use."""

import json
from pathlib import PureWindowsPath
from stat import S_ISREG


def _weight_file(path):
    info = path.stat()
    if not S_ISREG(info.st_mode) or info.st_size == 0:
        return False
    if info.st_size <= 1024:
        with path.open("rb") as stream:
            return not stream.read(64).startswith(
                b"version https://git-lfs.github.com/spec/"
            )
    return True


def is_model_weight(path):
    try:
        if not _weight_file(path):
            return False
        if not path.name.endswith(".index.json"):
            return True
        with path.open(encoding="utf-8") as stream:
            index = json.load(stream)
        weights = index.get("weight_map") if isinstance(index, dict) else None
        if not isinstance(weights, dict) or not weights:
            return False
        extension = (
            ".safetensors" if path.name.startswith("model.safetensors") else ".bin"
        )
        return all(
            isinstance(name, str)
            and PureWindowsPath(name).name == name
            and name.endswith(extension)
            and _weight_file(path.parent / name)
            for name in set(weights.values())
        )
    except (OSError, ValueError, TypeError):
        return False
