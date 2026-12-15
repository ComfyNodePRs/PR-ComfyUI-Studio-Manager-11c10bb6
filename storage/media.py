"""Manage regular files in the running instance's input and output folders."""

import hashlib
import os
import stat
from pathlib import Path

from .library import validate_name
from .publisher import FilePublisher


def component(name):
    validate_name(name)
    if name.startswith(".") or ":" in name or name.endswith((" ", ".")):
        raise ValueError("Choose a valid file or folder.")
    return name


class MediaFolder:
    validate_name = staticmethod(component)

    def __init__(self, folder_paths, library, area):
        if area not in ("input", "output"):
            raise ValueError("Choose a valid file or folder.")
        self.area = area
        self.library = library
        self.lock = library.lock
        self.reserve = library.reserve
        self.check_write = library.check_write
        self.base = Path(folder_paths.get_directory_by_type(area)).resolve(strict=True)
        self.root = hashlib.sha256(os.fsencode(self.base)).hexdigest()

    def directory(self, root, path, write=True):
        if root != self.root:
            raise ValueError("The file location changed. Refresh the list and try again.")
        parts = [component(p) for p in path.split("/")] if path else []
        folder = self.base.joinpath(*parts)
        if folder.resolve(strict=True) != folder or not folder.is_dir():
            raise PermissionError
        if write and not self.library.can_write_storage(folder):
            raise PermissionError
        return folder

    def file(self, root, path, write=False):
        if path.startswith("/"):
            raise ValueError("Choose a valid file or folder.")
        parent, _, name = path.rpartition("/")
        target = self.directory(root, parent, write) / component(name)
        if not stat.S_ISREG(target.lstat().st_mode):
            raise PermissionError
        return target

    def entries(self, root, *, folder="", q="", folders_only=False):
        search = q.strip().lower()
        entries = []
        pending = ["" if search else folder]
        while pending:
            path = pending.pop()
            folder = self.directory(root, path, write=False)
            writable = self.library.can_write_storage(folder)
            if not search or not path:
                entries.append({"path": path, "directory": True, "writable": writable})
            with os.scandir(folder) as children:
                for child in children:
                    try:
                        name = component(child.name)
                        info = child.stat(follow_symlinks=False)
                    except (FileNotFoundError, ValueError):
                        continue
                    relative = f"{path}/{name}" if path else name
                    if stat.S_ISDIR(info.st_mode):
                        if search:
                            pending.append(relative)
                        else:
                            entries.append({
                                "path": relative, "directory": True,
                                "writable": self.library.can_write_storage(Path(child.path)),
                            })
                    elif not folders_only and stat.S_ISREG(info.st_mode) and search in relative.lower():
                        entries.append({
                            "path": relative,
                            "size": info.st_size,
                            "mtime": info.st_mtime,
                            "writable": writable,
                        })
        return entries

    def change(self, root, path, name):
        with self.lock:
            source = self.file(root, path, write=True)
            self.check_write(source)
            if name is None:
                source.unlink()
                return
            target = source.with_name(component(name))
            if target.suffix.lower() != source.suffix.lower():
                raise ValueError("Enter a new file name with the same extension.")
            self.check_write(target)
            os.link(source, target)
            try:
                source.unlink()
            except OSError:
                target.unlink()
                raise

    def upload(self, root, path, name):
        if self.area != "input":
            raise PermissionError
        return FilePublisher(self, root, path, name)
