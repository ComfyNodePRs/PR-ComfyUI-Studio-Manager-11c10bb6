"""Resumable transfers. Only the private journal contains the source URLs."""

import json
import re
import shutil
from contextlib import suppress
from pathlib import Path
from urllib.parse import unquote

from ..storage.library import validate_name
from ..storage.publisher import FilePublisher
from .archives import Installation, check_url
from .providers import DownloadError, parse_source, save_json
from .task import Transfer


class DownloadStore:
    def __init__(self, library, directory):
        self.library = library
        self.directory = Path(directory) / "downloads"

    def manifest(self, task_id):
        return self.directory / (task_id + ".json")

    def save(self, task_id, record):
        self.directory.mkdir(parents=True, exist_ok=True, mode=0o700)
        save_json(self.manifest(task_id), record)

    def read(self, task_id):
        record = json.loads(self.manifest(task_id).read_text("utf-8"))
        progress = record.pop("progress", [0, None])
        if "files" in record:
            if (
                set(record)
                != {
                    "root",
                    "path",
                    "core",
                    "files",
                    "hashes",
                    "size_bytes",
                    "anonymous",
                }
                or not isinstance(record["root"], str)
                or not isinstance(record["hashes"], dict)
            ):
                raise ValueError("This transfer cannot be resumed.")
        elif set(record) - {"sha256", "anonymous"} != {
            "url",
            "root",
            "path",
            "name",
        } or not all(
            isinstance(v, str) for key, v in record.items() if key != "anonymous"
        ):
            raise ValueError("This transfer cannot be resumed.")
        return record, progress

    def resume(self, manager, task_id):
        record, (received, total) = self.read(task_id)
        if (
            type(received) is not int
            or received < 0
            or (total is not None and (type(total) is not int or total < 0))
        ):
            raise ValueError("This transfer cannot be resumed.")
        transfer = Installation if "files" in record else Download
        run = transfer(manager, **record, task_id=task_id)
        run.task.update(received=received, total=total or run.task["total"])
        return run

    def save_progress(self, task):
        record, _ = self.read(task["id"])
        record["progress"] = [task["received"], task["total"]]
        self.save(task["id"], record)

    def restore(self, manager):
        for path in sorted(
            self.directory.glob("*.json"), key=lambda p: p.stat().st_mtime
        ):
            if not re.fullmatch(r"[0-9a-f]{32}", path.stem):
                continue
            try:
                task = self.resume(manager, path.stem).task
                task["status"] = "stopped"
                yield task
            except (AttributeError, KeyError, ValueError, OSError, TypeError):
                continue

    def workspace(self, task):
        return self.library.directory(task["root"]) / (".studio-download-" + task["id"])

    def prepare_workspace(self, task):
        with self.library.lock:
            work = self.workspace(task)
            work.mkdir(mode=0o700, exist_ok=True)
            if work.is_symlink() or not work.is_dir():
                raise DownloadError("The temporary download folder is unavailable.")
            return work

    def complete(self, task, work):
        shutil.rmtree(work, ignore_errors=True)
        with suppress(OSError):
            self.remove(task["id"])

    def remove(self, task_id):
        self.manifest(task_id).unlink(missing_ok=True)

    def clear(self, task):
        cleaned = True
        if task["status"] != "completed":
            try:
                with self.library.lock:
                    work = self.workspace(task)
                if work.is_symlink():
                    work.unlink()
                elif work.exists():
                    shutil.rmtree(work)
            except (OSError, ValueError):
                cleaned = False  # A removable disk may no longer be registered.
        self.remove(task["id"])
        return cleaned


class Download(Transfer):
    def __init__(
        self,
        manager,
        url,
        root,
        path,
        name="",
        sha256="",
        *,
        task_id=None,
        anonymous=False,
    ):
        if not isinstance(anonymous, bool):
            raise DownloadError("Use a valid request format.")
        if anonymous:
            filename = unquote(check_url(url).path.rsplit("/", 1)[-1])
            provider = "http"
        else:
            source = parse_source(url)
            filename = source.filename.rsplit("/", 1)[-1]
            provider = source.provider
        if not name and not filename:
            raise DownloadError("Enter a name for the downloaded file.")
        name = validate_name(name or filename)
        super().__init__(
            manager, "download", root, path, name, "download", task_id=task_id
        )
        self.task["provider"] = provider
        self.record = {"url": url.strip(), "root": root, "path": path, "name": name}
        if anonymous:
            self.record["anonymous"] = True
        if sha256:
            self.record["sha256"] = sha256
        self.task["_resumable"] = True

    def prepare(self):
        self.publisher = FilePublisher(
            self.library, self.task["root"], self.task["path"], self.task["name"]
        )
        self.scope.callback(self.publisher.close)

    def execute(self):
        work = self.manager.store.prepare_workspace(self.task)
        source = self.fetch(
            self.record["url"],
            work,
            self.progress,
            self.record.get("sha256"),
            anonymous=self.record.get("anonymous", False),
        )
        size = source.stat().st_size
        self.update(phase="publish")
        self.publisher.publish(source)
        self.progress(size, size)
        self.manager.store.complete(self.task, work)
