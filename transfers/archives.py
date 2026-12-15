"""Stage and install archives or individual model files into a library directory."""

import hashlib
import os
import re
import tempfile
from pathlib import Path
from urllib.parse import urlsplit

from ..storage.library import AUTODL_DIRECTORY
from ..storage.publisher import publish_tree
from ..storage.weights import is_model_weight
from .extraction import extract, relative_path, required_groups
from .providers import DownloadError
from .task import Transfer, public_task
from .worker import verify_digest


def public_archive(path):
    mount = AUTODL_DIRECTORY.resolve()
    try:
        relative = Path(path).relative_to(AUTODL_DIRECTORY)
    except ValueError as exc:
        raise ValueError("Choose an archive from the public model library.") from exc
    actual = (mount / relative_path(relative.as_posix())).resolve(strict=True)
    if not actual.is_relative_to(mount) or not actual.is_file():
        raise ValueError("Choose an archive from the public model library.")
    return actual


def check_url(url):
    if not isinstance(url, str) or not url or len(url) > 16384:
        raise ValueError("Enter a download link for the file.")
    parts = urlsplit(url)
    if (
        parts.scheme not in ("http", "https")
        or not parts.hostname
        or parts.username is not None
    ):
        raise ValueError("Enter a valid download link for the file.")
    return parts


def _file_sources(files, hashes, sha256):
    if not isinstance(files, dict) or not files:
        raise ValueError("Choose the file to install.")
    if sha256 and (len(files) != 1 or hashes is not None):
        raise ValueError("Choose one file to verify.")
    if hashes is not None and (
        not isinstance(hashes, dict)
        or hashes.keys() != files.keys()
        or any(
            not isinstance(value, str) or not re.fullmatch(r"[0-9a-f]{64}", value)
            for value in hashes.values()
        )
    ):
        raise ValueError("The model file requirement is invalid.")
    result = {}
    for name, url in files.items():
        path = relative_path(name)
        if not path.parts or path.as_posix() != name:
            raise ValueError("Invalid model file path.")
        check_url(url)
        result[path] = (url, hashes[name] if hashes is not None else sha256)
    return result


class Installation(Transfer):
    def __init__(
        self,
        manager,
        root,
        path,
        core,
        *,
        url=None,
        public_path=None,
        files=None,
        hashes=None,
        size_bytes=None,
        anonymous=False,
        sha256="",
        subdirectory="",
        preferred=frozenset(),
        body=None,
        task_id=None,
    ):
        if sum(v is not None for v in (url, public_path, files, body)) != 1:
            raise ValueError("Select a model source.")
        if hashes is not None and files is None:
            raise ValueError("The model file requirement is invalid.")
        if (
            not isinstance(anonymous, bool)
            or (
                size_bytes is not None
                and (type(size_bytes) is not int or size_bytes <= 0)
            )
            or (hashes is None and size_bytes is not None)
            or (anonymous and url is None and files is None)
        ):
            raise ValueError("The model file requirement is invalid.")
        self.relative = relative_path(path)
        self.core = required_groups(core)
        self.selected = relative_path(subdirectory)
        self.preferred = preferred
        self.url = url
        self.sha256 = sha256
        self.files = None
        self.size_bytes = size_bytes
        self.anonymous = anonymous
        self.cache = None
        self.archive = None
        phase = "download"
        if files is not None:
            if self.selected.parts or preferred:
                raise ValueError("Only archives can specify a folder to extract.")
            self.files = _file_sources(files, hashes, sha256)
        elif public_path is not None:
            self.archive = public_archive(public_path)
            phase = "extract"
        elif body is not None:
            phase = "upload"
        else:
            check_url(url)
        super().__init__(
            manager,
            "install",
            root,
            path,
            self.relative.name or root,
            phase,
            task_id=task_id,
            body=body,
        )
        if hashes is not None:
            self.task.update(_resumable=True, total=size_bytes)
            self.record = {
                "root": root,
                "path": path,
                "core": core,
                "files": files,
                "hashes": hashes,
                "size_bytes": size_bytes,
                "anonymous": anonymous,
            }

    def prepare(self):
        root = self.task["root"]
        with self.library.lock:
            base = self.library.directory(root)
            ancestor = base
            for part in self.relative.parts:
                child = ancestor / part
                if not os.path.lexists(child):
                    break
                ancestor = self.library.directory(
                    root, child.relative_to(base).as_posix()
                )
            self.lease = self.scope.enter_context(
                self.library.reserve(base / self.relative, tree=True)
            )
            self.scope.enter_context(self.library.hold_directory(ancestor))
            self.work = Path(
                self.scope.enter_context(
                    tempfile.TemporaryDirectory(prefix=".studio-archive-", dir=ancestor)
                )
            )
        self.lease.snapshot()

    def _bundle_file(self, url, target, digest, index, progress):
        # Rebuild the publish tree from listed files only. Never merge a previous
        # attempt's workspace, which may contain partial files or SDK metadata.
        folder = self.cache / f"{index}-{digest}"
        cached = folder.with_suffix(".complete")
        folder.mkdir(mode=0o700, exist_ok=True)
        if folder.is_symlink() or cached.is_symlink():
            raise DownloadError("The temporary download folder is unavailable.")
        if cached.is_file():
            # Unlike fresh downloads, this recheck runs outside the worker process.
            checksum = hashlib.sha256()
            with cached.open("rb") as stream:
                while chunk := stream.read(1024 * 1024):
                    self.worker.check()
                    checksum.update(chunk)
            if checksum.hexdigest() != digest:
                cached.unlink()
        if not cached.exists():
            downloaded = self.fetch(
                url, folder, progress, digest, direct=True, anonymous=self.anonymous
            )
            downloaded.rename(cached)
        try:
            os.link(cached, target)
        except OSError:
            # Nested mounts and some external drives do not support hard links.
            with cached.open("rb") as src, target.open("xb") as dst:
                while chunk := src.read(1024 * 1024):
                    self.worker.check()
                    dst.write(chunk)

    def download(self, url, target, offset=0, last=True, sha256=None, index=0):
        def progress(received, total):
            expected = offset + total if last and total else None
            self.progress(offset + received, self.size_bytes or expected)

        target.parent.mkdir(parents=True, exist_ok=True)
        if self.cache:
            self._bundle_file(url, target, sha256, index, progress)
            return
        with tempfile.TemporaryDirectory(dir=self.work) as folder:
            downloaded = self.fetch(
                url,
                Path(folder),
                progress,
                sha256,
                direct=True,
                anonymous=self.anonymous,
            )
            downloaded.rename(target)

    def prepare_files(self, stage, files):
        if self.task.get("_resumable"):
            self.cache = self.manager.store.prepare_workspace(self.task)
        received = 0
        for index, (path, (url, digest)) in enumerate(files.items(), start=1):
            self.worker.check()
            target = stage / path
            last = index == len(files)
            self.download(url, target, received, last, sha256=digest, index=index)
            received += target.stat().st_size
            if last or received > self.task["received"]:
                self.progress(received, received if last else self.size_bytes)
        self.update(phase="install")
        if not all(is_model_weight(stage / name) for name in files) or not all(
            any(is_model_weight(stage / name) for name in group) for group in self.core
        ):
            raise ValueError(
                "The downloaded model file is incomplete. Check the source and try again."
            )

    def execute(self):
        stage = self.work / "contents"
        stage.mkdir()
        if self.files:
            self.prepare_files(stage, self.files)
            content = stage
        else:
            archive = self.archive or self.work / "archive"
            if self.body:
                with archive.open("xb") as stream:
                    self.body.receive(stream, self.progress)
            elif self.url:
                self.download(self.url, archive)
            self.update(phase="extract")
            if self.body:
                # The HTTP client can now poll while we unpack and publish.
                self.body.respond(public_task(self.task))
            verify_digest(archive, self.sha256)
            content = extract(archive, stage, self.selected, self.core, self.preferred)
            self.update(phase="install")
        publish_tree(
            self.library,
            self.task["root"],
            self.relative,
            content,
            self.work,
            self.lease,
        )
        if self.cache:
            self.manager.store.complete(self.task, self.cache)
