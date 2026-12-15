"""Select and extract a single model from a ZIP or TAR archive."""

import errno
import os
import shutil
import stat
import tarfile
import zipfile
from pathlib import Path

from ..storage.library import validate_name
from ..storage.weights import is_model_weight


def relative_path(name):
    if not isinstance(name, str) or name.startswith("/") or "\\" in name:
        raise ValueError("Invalid file path inside the archive.")
    return Path(*(validate_name(p) for p in name.split("/") if p not in ("", ".")))


def required_groups(core):
    if not isinstance(core, list) or any(
        not isinstance(group, list) or not group for group in core
    ):
        raise ValueError("The model file requirement is invalid.")
    groups = [[relative_path(name) for name in group] for group in core]
    if any(not path.parts for group in groups for path in group):
        raise ValueError("The model file requirement is invalid.")
    return groups


def preferred_folders(values):
    if not isinstance(values, list):
        raise ValueError("Invalid model folder.")  # noqa: TRY004 -- Invalid request field.
    return {relative_path(name) for name in values}


def extract(archive, stage, subdirectory, core, preferred):
    def destination(name, is_directory):
        relative = relative_path(name)
        if not relative.is_relative_to(subdirectory):
            return None
        if core and any(
            part.casefold() in (".git", "__macosx") for part in relative.parts
        ):
            return None
        path = stage / relative.relative_to(subdirectory)
        if is_directory:
            path.mkdir(parents=True, exist_ok=True)
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
        return path

    def save(stream, path, size):
        if size > shutil.disk_usage(stage).free:
            raise OSError(errno.ENOSPC, "Not enough disk space.")
        # Create only new regular files. Permissions, devices and links from the
        # archive are never carried into the model library.
        with path.open("xb") as output:
            shutil.copyfileobj(stream, output, length=1024 * 1024)
            if output.tell() != size:
                raise ValueError("The archive is incomplete.")

    try:
        if zipfile.is_zipfile(archive):
            with zipfile.ZipFile(archive) as source:
                # A downloaded ZIP can contain multiple releases. Its directory
                # lets us avoid inflating other releases onto the instance disk.
                if core and preferred and not subdirectory.parts:
                    files = {
                        relative_path(e.filename)
                        for e in source.infolist()
                        if e.file_size
                    }
                    matches = [
                        p
                        for p in preferred
                        if all(
                            any(p / name in files for name in group) for group in core
                        )
                    ]
                    if len(matches) == 1:
                        subdirectory = matches[0]
                for entry in source.infolist():
                    path = destination(entry.filename, entry.is_dir())
                    if path is None:
                        continue
                    kind = stat.S_IFMT(entry.external_attr >> 16)
                    if kind not in (0, stat.S_IFREG, stat.S_IFDIR):
                        raise ValueError(
                            "Choose an archive containing only regular files and folders."
                        )
                    if not entry.is_dir():
                        with source.open(entry) as stream:
                            save(stream, path, entry.file_size)
        else:
            # Stream TAR members in order, including compressed TARs without a suffix.
            with tarfile.open(archive, "r|*") as source:
                for entry in source:
                    path = destination(entry.name, entry.isdir())
                    if path is None:
                        continue
                    if not (entry.isfile() or entry.isdir()):
                        raise ValueError(
                            "Choose an archive containing only regular files and folders."
                        )
                    if entry.isfile():
                        with source.extractfile(entry) as stream:
                            save(stream, path, entry.size)
    except (
        zipfile.BadZipFile,
        tarfile.TarError,
        EOFError,
        RuntimeError,
        NotImplementedError,
    ) as exc:
        raise ValueError(
            "Could not extract the archive. Choose a complete ZIP or TAR file."
        ) from exc
    return _contents(stage, core, preferred)


def _contents(stage, core, preferred):
    if not core:
        if not any(p.is_file() for p in stage.rglob("*")):
            raise ValueError("The archive is empty.")
        return stage
    candidates = []
    for directory, _, _ in os.walk(stage):
        folder = Path(directory)
        if all(any(is_model_weight(folder / name) for name in group) for group in core):
            candidates.append(folder)
    if len(candidates) > 1:
        candidates = [
            folder for folder in candidates if folder.relative_to(stage) in preferred
        ]
    if len(candidates) != 1:
        raise ValueError(
            "The archive must contain all files for exactly one version of the selected model."
        )
    return candidates[0]
