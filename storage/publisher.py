"""Publish staged model files without overwriting concurrent changes."""

import errno
import os
import shutil
import stat
from contextlib import ExitStack
from pathlib import Path
from uuid import uuid4


class FilePublisher:
    """Reserve a name while queued, pin the folder only when writing to disk."""

    def __init__(self, library, root, path, name):
        self.library = library
        self.root = root
        self.path = path
        self.name = library.validate_name(name)
        self.dir_fd = None
        self.stream = None
        with library.lock, ExitStack() as scope:
            self.directory = library.directory(root, path, write=True)
            target = self.directory / self.name
            self.lease = scope.enter_context(library.reserve(target))
            if os.path.lexists(target):
                raise FileExistsError
            self.identity = self.directory.stat()
            self.scope = scope.pop_all()

    def _check(self):
        current = self.library.directory(self.root, self.path, write=True)
        self.library.check_write(current / self.name, reservation=self.lease)
        if self.dir_fd is None and {os.open, os.unlink, os.link} <= os.supports_dir_fd:
            self.dir_fd = os.open(current, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
            self.scope.callback(os.close, self.dir_fd)
        if not os.path.samestat(self.identity, current.stat()) or (
            self.dir_fd is not None
            and not os.path.samestat(self.identity, os.fstat(self.dir_fd))
        ):
            raise ValueError("Save location changed, please re-select the folder.")

    def _location(self, name):
        return name if self.dir_fd is not None else self.directory / name

    def stage(self):
        with self.library.lock:
            self._check()
            self.temporary = self._location(".studio-upload-" + uuid4().hex)
            fd = os.open(
                self.temporary,
                os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0),
                0o600,
                dir_fd=self.dir_fd,
            )
            self.scope.callback(self._remove_temporary)
            self.stream = self.scope.enter_context(os.fdopen(fd, "wb"))
            return self.stream

    def _link(self, source, *, staged=False):
        with self.library.lock:
            self._check()
            os.link(
                source,
                self._location(self.name),
                src_dir_fd=self.dir_fd if staged else None,
                dst_dir_fd=self.dir_fd,
            )

    def publish(self, source=None):
        if source is not None:
            try:
                self._link(source)
                return
            except OSError as exc:
                if exc.errno != errno.EXDEV:
                    raise
            # A nested mount needs a copy. Keep other folders available while it runs.
            with source.open("rb") as stream:
                shutil.copyfileobj(stream, self.stage(), length=1024 * 1024)
        self.stream.close()
        self._link(self.temporary, staged=True)

    def _remove_temporary(self):
        try:
            # Without a directory descriptor the original path may have been reused.
            if self.dir_fd is not None or os.path.samestat(
                self.identity, self.directory.stat()
            ):
                os.unlink(self.temporary, dir_fd=self.dir_fd)
        except FileNotFoundError:
            pass

    def close(self):
        self.scope.close()


def publish_tree(library, root, path, content, work, lease):
    """Merge a verified tree, retaining unrelated files and rolling back failed moves."""
    base = library.directory(root)
    changes = []
    backup = work / "backup"
    backup.mkdir()

    def verify(target):
        try:
            lease.verify(target)
        except FileExistsError as exc:
            raise ValueError(
                "The destination changed during installation. Check the files and try again."
            ) from exc

    def ensure_directory(relative):
        target = base / relative
        if not os.path.lexists(target):
            library.mkdir(
                root,
                relative.parent.as_posix() if relative.parent.parts else "",
                relative.name,
                reservation=lease,
            )
            changes.append((target, "directory", None))
        return library.directory(root, relative.as_posix() if relative.parts else "")

    # Move complete subtrees as a unit whenever a folder is new.
    def merge(source, relative):
        parent = ensure_directory(relative)
        for child in source.iterdir():
            target = parent / child.name
            verify(target)
            if not os.path.lexists(target):
                child.rename(target)
                changes.append((target, "new", child))
            elif child.is_dir():
                merge(child, relative / child.name)
            else:
                mode = target.lstat().st_mode
                if not (stat.S_ISREG(mode) or stat.S_ISLNK(mode)):
                    raise FileExistsError(
                        "Another item already uses this model file path."
                    )
                original = backup / str(len(changes))
                target.rename(original)
                changes.append((target, "replaced", original))
                child.rename(target)

    with library.lock:
        try:
            relative = Path()
            for part in path.parts[:-1]:
                relative /= part
                ensure_directory(relative)
            verify(base / path)
            if path.parts and not os.path.lexists(base / path):
                content.rename(base / path)
                return
            merge(content, path)
        except BaseException:
            for target, action, previous in reversed(changes):
                if action == "directory":
                    target.rmdir()
                elif action == "new":
                    target.rename(previous)
                else:
                    os.replace(previous, target)
            raise
