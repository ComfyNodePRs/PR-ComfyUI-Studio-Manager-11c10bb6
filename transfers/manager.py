"""Schedule every model transfer against the same worker and destination limits."""

import threading
from collections import deque
from contextlib import suppress

from .archives import Installation
from .downloads import Download, DownloadStore
from .task import error_message, public_task
from .uploads import FileUpload


class TransferManager:
    def __init__(self, library, token_for, state_dir, *, concurrency=2):
        self.library = library
        self.token_for = token_for
        self.store = DownloadStore(library, state_dir)
        self.tasks = {task["id"]: task for task in self.store.restore(self)}
        self.lock = threading.Lock()
        # Never wait for an interrupted transfer while holding the registry lock.
        self.commands = threading.Lock()
        self.pending = deque()
        self.runs = {}
        if concurrency < 1:
            raise ValueError("At least one transfer worker is required.")
        self.concurrency = concurrency
        self.workers = 0

    def list(self):
        with self.lock:
            return [public_task(task) for task in reversed(self.tasks.values())]

    def get(self, task_id):
        with self.lock:
            return public_task(self.tasks[task_id])

    def download(self, url, root, path="", name="", sha256="", *, anonymous=False):
        return self._submit(
            Download(self, url, root, path, name, sha256, anonymous=anonymous)
        )

    def install(self, root, path, core, **options):
        return self._submit(Installation(self, root, path, core, **options))

    def upload(self, root, path, name, body, task_id=None, *, storage=None):
        return self._submit(FileUpload(self, root, path, name, body, task_id, storage))

    def _submit(self, run, *, retry=False):
        task = run.task
        key = task["id"]
        try:
            run.prepare()
            if task.get("_resumable") and not retry:
                self.store.save(key, run.record)
            with self.lock:
                if run.body and run.body.stopped:
                    raise ValueError("Upload stopped.")
                if key in self.tasks and not retry:
                    raise ValueError("This transfer is already listed.")
                # Start only as many daemon threads as there is actual work.
                # The threads drain the FIFO, then exit without retaining the manager.
                if self.workers < self.concurrency:
                    try:
                        threading.Thread(
                            target=self._drain, daemon=True, name="studio-transfer"
                        ).start()
                    except RuntimeError as exc:
                        raise ValueError(
                            "The transfer could not start. Try again."
                        ) from exc
                    self.workers += 1
                self.tasks[key] = task
                self.runs[key] = run
                self.pending.append(run)
                return public_task(task)
        except BaseException:
            run.scope.close()
            if task.get("_resumable") and not retry:
                self.store.remove(key)
            raise

    def _drain(self):
        while True:
            with self.lock:
                if not self.pending:
                    self.workers -= 1
                    return
                run = self.pending.popleft()
                run.task["status"] = "running"
            error = None
            try:
                run.execute()
            except Exception as exc:  # noqa: BLE001 -- background jobs report safe errors
                error = error_message(exc, run.task["phase"])
            self._finish(run, error)

    def _finish(self, run, error=None):
        try:
            run.scope.close()
        except OSError as exc:
            error = error or error_message(exc, run.task["phase"])
        if run.task.get("_resumable") and (error or run.worker.stopped.is_set()):
            with suppress(OSError, ValueError):
                self.store.save_progress(run.task)
        with self.lock:
            task = run.task
            if run.worker.stopped.is_set():
                task.update(status="stopped", error=None)
            else:
                task.update(status="failed" if error else "completed", error=error)
            del self.runs[task["id"]]
            if run.body:
                run.body.respond(public_task(task))
            run.done.set()

    def disconnect(self, task_id, body):
        """Release an abandoned upload before its turn in the queue."""
        with self.lock:
            run = self.runs.get(task_id)
            if not run or run.body is not body or run.task["status"] != "queued":
                return  # A running upload detects the disconnect on its own read.
            self.pending.remove(run)
            run.task["status"] = "stopping"
        self._finish(run, "The upload is incomplete. Select the file again.")

    def _interrupt(self, task_id):
        with self.lock:
            task = self.tasks[task_id]
            run = self.runs.get(task_id)
            if run is None:
                return task
            if "stop" not in public_task(task)["actions"]:
                raise ValueError("This transfer cannot be stopped now.")
            queued = task["status"] == "queued"
            task["status"] = "stopping"
            if queued:
                self.pending.remove(run)
            run.stop()
        if queued:
            self._finish(run)
        else:
            run.done.wait()
        return task

    def stop(self, task_id):
        with self.commands:
            return public_task(self._interrupt(task_id))

    def retry(self, task_id):
        with self.commands:
            task = self.get(task_id)
            if "retry" not in task["actions"]:
                raise ValueError("This transfer cannot be resumed.")
            run = self.store.resume(self, task_id)
            run.progress(task["received"], task["total"])
            return self._submit(run, retry=True)

    def discard(self, task_id):
        with self.commands:
            if "discard" not in self.get(task_id)["actions"]:
                raise ValueError("This transfer cannot be stopped now.")
            task = self._interrupt(task_id)
            cleaned = True
            if task.get("_resumable"):
                cleaned = self.store.clear(task)
            with self.lock:
                del self.tasks[task_id]
            return cleaned
