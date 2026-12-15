"""Download immutable ModelScope revisions with the official client."""

import re
import shutil
import threading
import uuid
from pathlib import Path

from .common import DownloadError


def download(source, token, work, progress):
    from modelscope_hub import HubApi

    class Progress:
        def __init__(self, filename, file_size):
            self.total = file_size if file_size and file_size > 0 else None
            self.received = 0
            self.lock = threading.Lock()

        def update(self, size):
            with self.lock:
                self.received += size
                progress(self.received, self.total)

        def end(self):
            pass

    api = HubApi(token=token, endpoint=source.endpoint)
    folder = source.filename.rpartition("/")[0]
    listing = api.legacy.list_repo_files(
        repo_id=source.repo,
        repo_type="model",
        revision=source.revision,
        recursive=False,
        root=folder or None,
    )
    info = next(
        (
            f
            for f in listing
            if f.get("Path") == source.filename and f.get("Type") != "tree"
        ),
        None,
    )
    if info is None:
        raise DownloadError("Could not find this file on ModelScope. Check the link.")
    # Branches can advance between attempts. The SDK verifies the listed digest and
    # stages each immutable revision separately, so it never appends to an older model.
    commit = info.get("Revision", "")
    version = (
        commit
        if isinstance(commit, str) and re.fullmatch(r"[0-9a-fA-F]{40,64}", commit)
        else None
    )
    checksum = info.get("Sha256")
    checksum = (
        checksum
        if isinstance(checksum, str) and re.fullmatch(r"[0-9a-fA-F]{64}", checksum)
        else None
    )
    stage = work / (version or checksum or uuid.uuid4().hex)
    for previous in work.iterdir():
        if previous != stage and previous.is_dir() and not previous.is_symlink():
            shutil.rmtree(previous)
    return Path(
        api.downloader.download_file(
            repo_id=source.repo,
            repo_type="model",
            file_path=source.filename,
            revision=version or source.revision,
            local_dir=stage,
            file_size=info.get("Size") or None,
            expected_sha256=checksum,
            progress_callbacks=[Progress],
        )
    )
