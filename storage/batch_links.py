"""Preview and create literal, no-overwrite model links on the ComfyUI host."""

import os
import re
import shlex
from pathlib import Path

from .library import AUTODL_DIRECTORY, validate_name
from .reservations import ReservationConflict

AUTODL_DATA_DIRECTORY = Path("/root/autodl-tmp")
COMMAND_FORMAT = "Enter ln -s followed by the source and destination paths. Quote paths that contain spaces."
WEIGHT_EXTENSIONS = {
    ".safetensors",
    ".gguf",
    ".ggml",
    ".pt",
    ".pt2",
    ".pth",
    ".ckpt",
    ".sft",
    ".bin",
    ".onnx",
    ".onnx_data",
    ".tflite",
}
APP_DIRS = {
    "comfyui",
    "custom_nodes",
    "user",
    "config",
    "configs",
    "web",
    "site-packages",
    "dist-packages",
    "venv",
    "bin",
    "etc",
    "lib",
    "scripts",
}


def _parse(line):
    lexer = shlex.shlex(line, posix=True, punctuation_chars=";&|<>()`")
    lexer.whitespace_split = True
    lexer.commenters = ""
    try:
        parts = list(lexer)
    except ValueError as exc:
        raise ValueError("Check for unclosed quotes or escape characters.") from exc
    if parts[:3] == ["ln", "-s", "--"]:
        del parts[2]
    if len(parts) != 4 or parts[:2] != ["ln", "-s"]:
        raise ValueError(COMMAND_FORMAT)
    if any(re.search(r"\$[\w({@$!?*#-]|`", word) for word in parts[2:]):
        raise ValueError("Enter the file path directly.")
    return parts[2], parts[3]


def _absolute(value):
    path = Path(value)
    if not path.is_absolute() or not path.name or value.endswith(("/", "\\")):
        raise ValueError("Enter an absolute path that includes the file name.")
    for part in path.parts[1:]:
        validate_name(part)
    return path


class _Locations:
    def __init__(self, library):
        self.library = library
        self.roots = tuple(Path(root["path"]) for root in library.roots())
        self.public = self._mount_path(AUTODL_DIRECTORY)
        self.data = self._mount_path(AUTODL_DATA_DIRECTORY)

    @staticmethod
    def _mount_path(path):
        try:
            return path.resolve()
        except (OSError, RuntimeError):
            # An unavailable optional disk must not block links within a local library.
            return path

    def paths(self, source_text, target_text):
        source = _absolute(source_text).resolve()
        # Check the resolved path too: a selectable file may itself be an alias.
        _absolute(str(source))
        if not any(source.is_relative_to(root) for root in (*self.roots, self.public)):
            raise ValueError("Choose a source file from a model directory, a shared location, or the public model library.")
        if not source.is_file():
            raise ValueError("Could not find the source file. Check the path and disk mount.")
        if not os.access(source, os.R_OK):
            raise ValueError("There is no permission to read the source file.")

        destination = _absolute(target_text)
        # AutoDL can expose its data disk through a top-level symlink.
        if destination.is_relative_to(AUTODL_DATA_DIRECTORY):
            destination = _absolute(
                str(self.data / destination.relative_to(AUTODL_DATA_DIRECTORY))
            )
        parent = destination.parent
        managed = any(parent.is_relative_to(root) for root in self.roots)
        if not managed:
            if not parent.is_relative_to(self.data) or self.data == Path(
                self.data.anchor
            ):
                raise ValueError("Choose a destination in a writable model directory or on the instance's data disk.")
            if destination.suffix.casefold() not in WEIGHT_EXTENSIONS:
                raise ValueError("Use a supported model weight file extension for links on the data disk.")
            # The data disk may also contain application code or a Python environment.
            if destination.name.startswith(".") or any(
                part.startswith(".") or part.casefold() in APP_DIRS
                for part in parent.relative_to(self.data).parts
            ):
                raise ValueError("Select the model repository directory in the data disc.")
        if parent.is_relative_to(self.public):
            raise ValueError("The public model catalogue is read-only, and please replace the target position.")
        if not parent.is_dir():
            raise ValueError("Create the destination folder first.")
        if parent.resolve(strict=True) != parent:
            raise ValueError("The target folder is linked softly, please fill in its actual path.")
        if not self.library.can_write_storage(parent):
            raise ValueError("The destination folder is read-only or lacks write permission.")
        self.library.check_write(destination)
        return source, destination


def _state(source, target):
    if not os.path.lexists(target):
        return "ready"
    if target.is_symlink():
        try:
            if target.resolve(strict=True) == source:
                return "exists"
        except (FileNotFoundError, NotADirectoryError):
            pass
    if not target.is_symlink() and target.is_dir():
        raise ValueError("The target is the folder, and please fill in the name of the soft link at the end of the path.")
    raise ValueError("The target location already has the same name file or other soft link.")


def _create(source, target):
    try:
        if {os.open, os.symlink} <= os.supports_dir_fd:
            # Resolve each parent by descriptor: a directory swapped for a link
            # between preview and creation cannot redirect the write.
            parent = target.parent
            flags = getattr(os, "O_PATH", os.O_RDONLY) | os.O_DIRECTORY | os.O_NOFOLLOW
            fd = os.open(parent.anchor, flags)
            try:
                for part in parent.parts[1:]:
                    child = os.open(part, flags, dir_fd=fd)
                    os.close(fd)
                    fd = child
                if not os.path.samestat(os.fstat(fd), parent.stat()):
                    raise ValueError("Target position has changed, recodify.")
                os.symlink(source, target.name, dir_fd=fd)
            finally:
                os.close(fd)
        else:
            if target.parent.resolve(strict=True) != target.parent:
                raise ValueError("Target position has changed, recodify.")
            target.symlink_to(source)
    except FileExistsError:
        # Another process may have just created the exact requested link.
        if _state(source, target) == "exists":
            return "exists"
        raise
    return "created"


def _message(exc):
    if isinstance(exc, (ValueError, ReservationConflict)):
        return str(exc)
    if isinstance(exc, PermissionError):
        return "There is no permission to create the symbolic link."
    return "Could not access the file. Check the path and permissions."


def batch_links(library, commands, *, execute=False):
    if (
        not isinstance(commands, str)
        or len(commands) > 1024 * 1024
        or len(commands.encode("utf-8", errors="replace")) > 1024 * 1024
    ):
        raise ValueError("Enter a soft link command that does not exceed 1 MB.")
    lines = [
        (n, line)
        for n, line in enumerate(commands.split("\n"), 1)
        if line.strip() and not line.lstrip().startswith("#")
    ]
    if not 1 <= len(lines) <= 256:
        raise ValueError("Enter 1 to 256 soft link commands at a time.")

    rows = []
    targets = {}
    with library.lock:
        locations = _Locations(library)
        for n, line in lines:
            row = {
                "line": n,
                "source": "",
                "target": "",
                "status": "invalid",
                "message": "",
            }
            rows.append(row)
            try:
                row["source"], row["target"] = _parse(line.strip())
                source, target = locations.paths(row["source"], row["target"])
                if target in targets and targets[target] != source:
                    raise ValueError("This batch specifies different source files for the same object.")
                targets[target] = source
                row["status"] = _state(source, target)
            except (ValueError, OSError, RuntimeError) as exc:
                row["message"] = _message(exc)
        if not execute or any(row["status"] == "invalid" for row in rows):
            return {"rows": rows, "executed": False}

        for row in rows:
            try:
                source, target = locations.paths(row["source"], row["target"])
                row["status"] = _create(source, target)
            except (ValueError, OSError, RuntimeError) as exc:
                row.update(status="failed", message=_message(exc))
    return {"rows": rows, "executed": True}
