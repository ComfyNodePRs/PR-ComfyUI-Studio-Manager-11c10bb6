"""Browse model storage and maintain files and symbolic links in ComfyUI's models folder."""

import hashlib
import os
import stat
from collections import Counter
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path, PureWindowsPath
from threading import RLock

from .reservations import TEMP_PREFIXES, Reservations

AUTODL_DIRECTORY = Path("/.autodl")


def _is_transfer_path(path):
    return any(part.casefold().startswith(TEMP_PREFIXES) for part in path.parts)


def registered_directories(folder_paths):
    """Yield loader locations in ComfyUI's search order, excluding transfer workspaces."""
    for label, (directories, _) in folder_paths.folder_names_and_paths.items():
        if label in {
            "configs",
            "custom_nodes",
            "datasets",
        } or label.casefold().startswith(TEMP_PREFIXES):
            continue
        for directory in directories:
            source = Path(directory)
            if not source.is_absolute() or _is_transfer_path(source):
                continue
            try:
                path = source.resolve(strict=True)
            except (OSError, RuntimeError):
                continue
            if path.is_dir() and not _is_transfer_path(path):
                yield label, path


def validate_name(name):
    if (
        not isinstance(name, str)
        or not name.strip()
        or name in {".", ".."}
        or "/" in name
        or "\\" in name
        or PureWindowsPath(name).drive
        or any(ord(char) < 32 for char in name)
    ):
        raise ValueError("Enter a valid file or folder name.")
    if name.casefold().startswith(TEMP_PREFIXES):
        raise ValueError("The name is for the file being transferred, change the name.")
    if os.name == "nt" and (
        PureWindowsPath(name).is_reserved()
        or name.endswith((" ", "."))
        or any(char in '<>:"|?*' for char in name)
    ):
        raise ValueError("This device does not support this name. Please change the name.")
    return name


@dataclass(frozen=True)
class Root:
    label: str
    path: Path
    kind: str


class Library:
    validate_name = staticmethod(validate_name)

    def __init__(self, models_directory, sources=(), registered=()):
        models = Path(models_directory).resolve()
        self._roots = {"models": Root("Default location", models, "local")}
        self.lock = RLock()
        self._busy_directories = Counter()
        self._reservations = Reservations(self.lock)
        self.reserve = self._reservations.reserve
        self.check_write = self._reservations.check_write
        self._read_only = set()
        try:
            self._read_only.add(AUTODL_DIRECTORY.resolve())
        except (OSError, RuntimeError):
            # An unavailable mount should not prevent use of the instance's own models.
            pass
        seen = {models}
        for kind, locations in (("shared", sources), ("registered", registered)):
            for label, source in locations:
                source = Path(source)
                if not source.is_absolute():
                    continue
                try:
                    path = source.resolve()
                except (OSError, RuntimeError):
                    continue
                if _is_transfer_path(source) or _is_transfer_path(path):
                    continue
                if kind == "shared":
                    self._read_only.add(path)
                if (
                    not path.is_dir()
                    or path in seen
                    or (kind == "registered" and models in path.parents)
                ):
                    continue
                seen.add(path)
                key = hashlib.sha256(os.fsencode(path)).hexdigest()[:16]
                self._roots[f"source-{key}"] = Root(label, path, kind)

        # A collection of category folders under the same parent is one model
        # library in the interface. Only its registered children are accessible.
        matches = Counter(
            root.path.parent
            for root in self._roots.values()
            if root.kind == "registered"
            and root.path.name.casefold() == root.label.casefold()
        )
        self._group_parents = {
            parent for parent, count in matches.items() if count >= 2
        }

        # Directory identities also catch alternate spellings on case-insensitive
        # volumes. Protect the roots themselves and their parents from being moved.
        self._read_only_ids = {
            self._identity(p.stat()) for p in self._read_only if p.is_dir()
        } - {None}
        self._link_sources = seen | self._read_only
        self._boundaries = {
            p for root in self._link_sources for p in (root, *root.parents)
        }
        self._boundary_ids = {
            self._identity(p.stat()) for p in self._boundaries if p.is_dir()
        } - {None}

    @classmethod
    def from_comfy(cls, folder_paths):
        sources = []
        for value in os.environ.get("STUDIO_MANAGER_SOURCE_DIRS", "").split(os.pathsep):
            if value:
                path = Path(value).expanduser()
                sources.append((path.name or str(path), path))
        library = cls(
            folder_paths.models_dir, sources, registered_directories(folder_paths)
        )
        # A fresh --base-directory can exist before its first model is installed.
        models = library._roots["models"].path
        if not models.is_dir() and not any(
            models.is_relative_to(p) for p in library._read_only
        ):
            models.mkdir(parents=True, exist_ok=True)
        return library

    def roots(self):
        locations = []
        for key, root in self._roots.items():
            location = {
                "id": key,
                "label": (root.path.name or str(root.path))
                if root.kind == "registered"
                else root.label,
                "path": str(root.path),
                "writable": self.is_writable(key),
                "kind": root.kind,
            }
            parent = root.path.parent
            if root.kind == "registered" and parent in self._group_parents:
                label = (
                    parent.parent.name
                    if parent.name.casefold() == "models"
                    else parent.name
                )
                location["group"] = {
                    "label": label or parent.name or str(parent),
                    "path": str(parent),
                }
            locations.append(location)
        return locations

    @staticmethod
    def _identity(info):
        return (info.st_dev, info.st_ino) if info.st_ino else None

    def _is_boundary(self, path, info):
        return (
            path in self._boundaries
            or self._identity(info) in self._boundary_ids
            or (self._identity(info) or path) in self._busy_directories
        )

    @contextmanager
    def hold_directory(self, directory):
        """Keep an archive workspace in place until it has been published or removed."""
        with self.lock:
            keys = [
                self._identity(path.stat()) or path
                for path in (directory, *directory.parents)
            ]
            self._busy_directories.update(keys)
        try:
            yield
        finally:
            with self.lock:
                for key in keys:
                    self._busy_directories[key] -= 1
                    if not self._busy_directories[key]:
                        del self._busy_directories[key]

    def _can_write_directory(self, root, directory):
        return self._roots[root].kind != "shared" and self.can_write_storage(directory)

    def can_write_storage(self, directory):
        """Check shared-source protections and permissions on an allowed directory."""
        if any(directory.is_relative_to(p) for p in self._read_only):
            return False
        if self._read_only_ids and any(
            self._identity(p.stat()) in self._read_only_ids
            for p in (directory, *directory.parents)
        ):
            return False
        return os.access(directory, os.W_OK | os.X_OK)

    def is_writable(self, root, path=""):
        try:
            directory = self.directory(root, path, write=False)
            return self._can_write_directory(root, directory)
        except (OSError, ValueError):
            return False

    def directory(self, root, path="", write=True):
        if not isinstance(root, str) or root not in self._roots:
            raise ValueError("Select a valid file location.")
        location = self._roots[root]
        if not isinstance(path, str) or path.startswith("/"):
            raise ValueError("Select a valid folder.")
        parts = [validate_name(part) for part in path.split("/")] if path else []
        directory = location.path.joinpath(*parts)
        # Directory links remain visible entries. They cannot become alternate
        # write paths into shared or unregistered storage.
        try:
            real = directory.resolve(strict=True)
        except RuntimeError as exc:
            raise ValueError("This folder link is broken.") from exc
        if real != directory:
            raise PermissionError("Open the folder from its original location.")
        if not directory.is_dir():
            raise NotADirectoryError("The selected location is not a folder.")
        if write and not self._can_write_directory(root, directory):
            raise PermissionError("This position is available for browsing and association only. Please select a writeable model folder.")
        return directory

    def _entry(self, root, path, write):
        if not isinstance(path, str) or not path:
            raise ValueError("Select a file or folder first.")
        parent, _, name = path.rpartition("/")
        if path.startswith("/"):
            raise ValueError("Select the file in the library.")
        entry = self.directory(root, parent, write=write) / validate_name(name)
        if write:
            self.check_write(entry)
        if write and self._is_boundary(entry, entry.lstat()):
            raise PermissionError("This folder contains the added model location, and please keep the folder.")
        return entry

    def _link_target(self, source):
        try:
            target = source.resolve(strict=True)
        except RuntimeError as exc:
            raise ValueError("This file link is broken.") from exc
        if not _is_transfer_path(target) and any(
            target.is_relative_to(directory) for directory in self._link_sources
        ):
            return target
        raise PermissionError("The original file is outside the configured model locations.")

    def _link_info(self, entry):
        info = {
            "target": os.readlink(entry.path),
            "broken": False,
            "linkable": False,
            "is_file": False,
        }
        try:
            target = entry.stat()
        except OSError:
            info["broken"] = True
            return info
        if stat.S_ISREG(target.st_mode):
            info["is_file"] = True
            info["size"] = target.st_size
            try:
                self._link_target(Path(entry.path))
            except (OSError, ValueError):
                return info
            info["linkable"] = True
        return info

    def list(self, root, path=""):
        with self.lock:
            directory = self.directory(root, path, write=False)
            writable = self._can_write_directory(root, directory)
            items = []
            with os.scandir(directory) as entries:
                for entry in entries:
                    if entry.name.casefold().startswith(TEMP_PREFIXES):
                        continue
                    try:
                        info = entry.stat(follow_symlinks=False)
                        if stat.S_ISDIR(info.st_mode):
                            kind = "directory"
                        elif stat.S_ISLNK(info.st_mode):
                            kind = "link"
                        elif stat.S_ISREG(info.st_mode):
                            kind = "file"
                        else:
                            continue
                        location = Path(entry.path)
                        item = {
                            "name": entry.name,
                            "path": "/".join(filter(None, (path, entry.name))),
                            "kind": kind,
                            "writable": writable
                            and not self._is_boundary(location, info)
                            and not self._reservations.occupied(location),
                            "mtime": info.st_mtime,
                            "size": info.st_size if kind == "file" else 0,
                        }
                        if kind == "link":
                            item.update(self._link_info(entry))
                        items.append(item)
                    except FileNotFoundError:
                        # Another application may have moved an entry mid-listing.
                        continue
        return sorted(
            items,
            key=lambda item: (
                item["kind"] != "directory",
                item["name"].casefold(),
                item["name"],
            ),
        )

    def mkdir(self, root, path, name, *, reservation=None):
        with self.lock:
            destination = self.directory(root, path) / validate_name(name)
            if os.path.lexists(destination):
                raise FileExistsError
            self.check_write(destination, reservation=reservation, mkdir=True)
            destination.mkdir()

    def rename(self, root, path, name):
        with self.lock:
            source = self._entry(root, path, write=True)
            self._move(source, source.with_name(validate_name(name)))

    def move(self, root, path, dest_root, dest_path):
        with self.lock:
            source = self._entry(root, path, write=True)
            destination = self.directory(dest_root, dest_path) / source.name
            self._move(source, destination)

    def _move(self, source, destination):
        mode = source.lstat().st_mode
        if source == destination:
            return
        self.check_write(destination)
        if os.path.lexists(destination):
            raise FileExistsError("A file or folder with that name already exists at the destination.")
        if stat.S_ISDIR(mode) and source in destination.parents:
            raise ValueError("A folder cannot be moved into its own subfolder.")
        if stat.S_ISLNK(mode) and source.parent != destination.parent:
            target = os.readlink(source)
            if not os.path.isabs(target):
                # Preserve the original target of an existing relative link.
                new_target = os.path.join(source.parent, target)
                destination.symlink_to(new_target, target_is_directory=source.is_dir())
                try:
                    source.unlink()
                except OSError:
                    destination.unlink()
                    raise
                return
        source.rename(destination)

    def link(self, root, path, dest_root, dest_path, name=None):
        with self.lock:
            source = self._entry(root, path, write=False)
            target = self._link_target(source)
            if not target.is_file():
                raise ValueError("Choose the source file to link.")
            destination = self.directory(dest_root, dest_path) / validate_name(
                source.name if name is None else name
            )
            self.check_write(destination)
            destination.symlink_to(target)

    def delete(self, root, path):
        with self.lock:
            entry = self._entry(root, path, write=True)
            if stat.S_ISDIR(entry.lstat().st_mode):
                entry.rmdir()
            else:
                entry.unlink()
