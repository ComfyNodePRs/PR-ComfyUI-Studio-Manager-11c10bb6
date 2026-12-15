"""Inspect the same voice model directory that the selected loader will use."""

from pathlib import Path

from .layout import PACKAGES, resolve_package


def voice_model_directories(folder_paths):
    result = {}
    for key in PACKAGES:
        directory, ready = resolve_package(folder_paths, key)
        if ready:
            result[key] = str(directory)
    return result


def inspect_package(folder_paths, library, key):
    directory, ready = resolve_package(folder_paths, key)
    directory = directory.resolve()
    storage = None
    for root in sorted(
        library.roots(), key=lambda r: len(Path(r["path"]).parts), reverse=True
    ):
        base = Path(root["path"])
        if not directory.is_relative_to(base):
            continue
        ancestor = directory
        while not ancestor.exists() and ancestor != base:
            ancestor = ancestor.parent
        if library.is_writable(
            root["id"],
            ancestor.relative_to(base).as_posix() if ancestor != base else "",
        ):
            storage = {
                "root": root["id"],
                "path": directory.relative_to(base).as_posix(),
            }
        break
    return {
        "location": str(directory),
        "ready": ready,
        "storage": storage,
    }
