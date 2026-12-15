"""Coordinate writes to model files and package directories."""

import os
import stat
import sys
import unicodedata
from collections import Counter
from contextlib import contextmanager
from pathlib import Path

TEMP_PREFIXES = (".studio-download-", ".studio-upload-", ".studio-archive-")


class ReservationConflict(FileExistsError):
    def __init__(self):
        super().__init__(
            "Another transfer is using this location. Choose a different location or wait for it to finish."
        )


def _key(path):
    # Most macOS volumes accept case and Unicode variants. WindowsPath already
    # handles case. Include missing path components in either case.
    if sys.platform == "darwin":
        return Path(unicodedata.normalize("NFD", str(path)).casefold())
    return path


class Reservations:
    """Index active targets and their ancestors under the library lock."""

    def __init__(self, lock):
        self._lock = lock
        self._targets = {}
        self._parents = Counter()

    def occupied(self, path):
        if not self._targets:
            return False
        key = _key(path)
        return (
            key in self._parents
            or key in self._targets
            or any(parent in self._targets for parent in key.parents)
        )

    def check_write(self, path, *, reservation=None, mkdir=False):
        """Call with the lock held through the filesystem mutation."""
        if reservation is not None:
            if self._targets.get(reservation.key) is not reservation:
                raise ReservationConflict
            if mkdir and reservation.tree:
                # Independent packages can create their shared missing parent.
                if path.is_relative_to(
                    reservation.target
                ) or reservation.target.is_relative_to(path):
                    return
            elif not reservation.tree and path == reservation.target:
                return
            raise ReservationConflict
        if self.occupied(path):
            raise ReservationConflict

    @contextmanager
    def reserve(self, target, *, tree=False):
        """Hold the destination, leaving unrelated I/O free to proceed."""
        lease = Reservation(target, tree=tree)
        with self._lock:
            self.check_write(target)
            self._targets[lease.key] = lease
            self._parents.update(lease.key.parents)
        try:
            yield lease
        finally:
            with self._lock:
                del self._targets[lease.key]
                for parent in lease.key.parents:
                    self._parents[parent] -= 1
                    if not self._parents[parent]:
                        del self._parents[parent]


def _version(info):
    identity = (info.st_dev, info.st_ino, stat.S_IFMT(info.st_mode))
    if stat.S_ISDIR(info.st_mode):
        # Installing a package changes the directory's own timestamps.
        return identity
    return (*identity, info.st_size, info.st_mtime_ns, info.st_ctime_ns)


class Reservation:
    """One validated destination. Only package installs replace existing files."""

    def __init__(self, target, *, tree):
        if not target.is_absolute() or ".." in target.parts:
            raise ValueError("Select an absolute destination.")
        self.target = target
        self.tree = tree
        self.key = _key(target)
        self._versions = None

    def snapshot(self):
        """Record replaceable files before transfer, outside the library lock."""
        if not self.tree or self._versions is not None:
            raise RuntimeError("Only a new package reservation can take a snapshot.")
        versions = {}
        try:
            info = self.target.lstat()
        except FileNotFoundError:
            self._versions = versions
            return
        if not stat.S_ISDIR(info.st_mode):
            raise NotADirectoryError
        versions[self.target] = _version(info)
        pending = [self.target]
        while pending:
            with os.scandir(pending.pop()) as entries:
                for entry in entries:
                    if entry.name.casefold().startswith(TEMP_PREFIXES):
                        continue
                    info = entry.stat(follow_symlinks=False)
                    path = Path(entry.path)
                    versions[path] = _version(info)
                    if stat.S_ISDIR(info.st_mode):
                        pending.append(path)
        self._versions = versions

    def verify(self, path):
        """Check a specific merge target before changing it, preserving unrelated edits."""
        if self._versions is None or not path.is_relative_to(self.target):
            raise RuntimeError("The destination is outside the package snapshot.")
        try:
            current = _version(path.lstat())
        except FileNotFoundError:
            current = None
        if self._versions.get(path) != current:
            raise FileExistsError("The destination changed during installation.")
