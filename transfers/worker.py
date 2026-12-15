"""Transfer one file in a process that can be interrupted even inside a blocking SDK."""

from __future__ import annotations

import errno
import hashlib
import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

if __package__:
    from . import providers
else:
    # Embedded interpreters can omit the script directory. Keep the standalone
    # worker's import path local to this import and out of the ComfyUI process.
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    try:
        import providers
    finally:
        sys.path.pop(0)

DownloadError = providers.DownloadError


def verify_digest(path, expected):
    if not expected:
        return
    with path.open("rb") as stream:
        digest = hashlib.sha256()
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    if digest.hexdigest() != expected:
        raise DownloadError(
            "The file does not match the selected model. Choose another source."
        )


def download_message(exc):
    # Network and SDK exception strings can contain signed URLs or access tokens.
    if isinstance(exc, DownloadError):
        return str(exc)
    if isinstance(exc, FileExistsError):
        return "A file with that name already exists in the destination folder."
    if isinstance(exc, ImportError):
        return "Install the dependencies in the plugin directory and try again."
    if isinstance(exc, PermissionError):
        return "There is no permission to write to the destination folder."
    if isinstance(exc, OSError) and exc.errno == errno.ENOSPC:
        return "Disk space is insufficient to allow for further downloads once space is available."
    return "Downloads are not completed. Check the network, file links and access tokens to try again."


class TransferWorker:
    def __init__(self):
        self.lock = threading.Lock()
        self.stopped = threading.Event()
        self.process = None

    def check(self):
        if self.stopped.is_set():
            raise DownloadError("Download stopped.")

    def stop(self):
        with self.lock:
            self.stopped.set()
            if self.process is not None:
                self.process.kill()

    def run(self, url, work, token, progress, *, sha256=None, direct=False):
        # Keep each SDK and all its network threads in one interruptible process.
        # The token travels over stdin, outside the process list and filesystem.
        with self.lock:
            self.check()
            process = subprocess.Popen(
                [sys.executable, "-u", __file__],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                text=True,
                encoding="utf-8",
            )
            self.process = process
        with process:
            try:
                args = {
                    "url": url,
                    "work": str(work),
                    "token": token,
                    "sha256": sha256,
                    "direct": direct,
                }
                process.stdin.write(json.dumps(args) + "\n")
                process.stdin.flush()
                result = None
                for line in process.stdout:
                    kind, *values = json.loads(line)
                    if kind == "progress":
                        progress(*values)
                    elif kind == "error":
                        raise DownloadError(values[0])
                    elif kind == "result":
                        result = Path(values[0])
                if process.wait() or result is None:
                    raise DownloadError(
                        "The transmission has been interrupted and can continue to be downloaded."
                    )
                return result
            finally:
                if process.poll() is None:
                    process.kill()


def _worker():
    # Only this stream speaks the protocol. Libraries can print to standard output.
    channel = os.fdopen(os.dup(sys.stdout.fileno()), "w", encoding="utf-8")
    os.dup2(sys.stderr.fileno(), sys.stdout.fileno())
    args = json.loads(sys.stdin.buffer.readline())

    def watch_parent():
        # EOF also stops native SDK/network threads if ComfyUI exits unexpectedly.
        os.read(sys.stdin.fileno(), 1)
        os._exit(0)

    threading.Thread(target=watch_parent, daemon=True).start()
    last_update = 0.0
    sent_bytes = 0
    lock = threading.Lock()

    def send(*event):
        channel.write(json.dumps(event) + "\n")
        channel.flush()

    def progress(received, total):
        nonlocal last_update, sent_bytes
        with lock:
            now = time.monotonic()
            if (
                now - last_update >= 0.2
                or (received and not sent_bytes)
                or received == total
            ):
                send("progress", received, total)
                last_update, sent_bytes = now, received

    try:
        path = providers.transfer(
            args["url"],
            Path(args["work"]),
            args["token"],
            progress,
            direct=args.get("direct", False),
        )
        try:
            verify_digest(path, args.get("sha256"))
        except DownloadError:
            if path.resolve().is_relative_to(Path(args["work"]).resolve()):
                path.unlink(missing_ok=True)
            raise
        send("result", str(path))
    except Exception as exc:  # noqa: BLE001 -- never expose URLs or tokens from SDK errors
        send("error", download_message(exc))
    finally:
        channel.close()


if __name__ == "__main__":
    _worker()
