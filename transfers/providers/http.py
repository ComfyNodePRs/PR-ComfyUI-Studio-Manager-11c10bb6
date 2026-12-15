"""Resume a direct HTTP download only when the server confirms file identity."""

import json
import re
from contextlib import suppress

from .common import DownloadError, save_json


def download(url, work, progress):
    import requests

    partial = work / "model.part"
    metadata = work / "resume.json"
    saved = None
    with suppress(FileNotFoundError, ValueError):
        saved = json.loads(metadata.read_text("utf-8"))
    validator = saved.get("validator") if isinstance(saved, dict) else None
    previous_total = saved.get("total") if isinstance(saved, dict) else None
    if not isinstance(validator, str):
        validator = None
    offset = partial.stat().st_size if validator and partial.is_file() else 0
    with requests.Session() as session:
        while True:
            headers = {"Accept-Encoding": "identity"}
            if offset:
                headers.update({"Range": f"bytes={offset}-", "If-Range": validator})
            with session.get(
                url, headers=headers, stream=True, timeout=(15, 45)
            ) as response:
                status = response.status_code
                if status == 416 and offset:
                    offset = 0
                    continue
                if status not in (200, 206):
                    raise DownloadError(
                        f"Download Address Back {status}, check links and access rights."
                    )
                if (
                    response.headers.get("Content-Type", "")
                    .lower()
                    .startswith("text/html")
                ):
                    raise DownloadError(
                        "This link opens a web page. Copy the file’s download link."
                    )
                encoding = response.headers.get("Content-Encoding", "identity").lower()
                length = response.headers.get("Content-Length", "")
                expected = (
                    int(length)
                    if length.isdecimal() and encoding == "identity"
                    else None
                )
                etag = response.headers.get("ETag", "")
                current = (
                    etag
                    if etag.startswith('"')
                    else response.headers.get("Last-Modified")
                )
                if status == 206:
                    match = re.fullmatch(
                        r"bytes (\d+)-(\d+)/(\d+)",
                        response.headers.get("Content-Range", ""),
                    )
                    if not match or encoding != "identity":
                        raise DownloadError(
                            "The download link returned invalid resume information."
                        )
                    start, end, total = map(int, match.groups())
                    if (
                        start != offset
                        or not start <= end < total
                        or expected not in (None, end - start + 1)
                    ):
                        raise DownloadError(
                            "Please change the link if the file returned with the download address is not correctly located."
                        )
                    if offset and (
                        (current and current != validator)
                        or previous_total not in (None, total)
                    ):
                        offset = 0
                        continue
                    expected_end = end + 1
                else:
                    offset, total, expected_end = 0, expected, expected
                with partial.open("ab" if offset else "wb") as output:
                    # Truncate old bytes before recording the identity of their replacement.
                    validator = (
                        (current or (validator if offset else None))
                        if encoding == "identity"
                        else None
                    )
                    previous_total = total
                    save_json(metadata, {"validator": validator, "total": total})
                    progress(offset, total)
                    for chunk in response.iter_content(128 * 1024):
                        if (
                            expected_end is not None
                            and offset + len(chunk) > expected_end
                        ):
                            raise DownloadError(
                                "Please change the link if the downloading address returns content that exceeds the file range."
                            )
                        output.write(chunk)
                        offset += len(chunk)
                        progress(offset, total)
                if expected_end is not None and offset != expected_end:
                    raise DownloadError(
                        "The file is incomplete. Resume the download to continue."
                    )
                if total is None or offset == total:
                    return partial
                if not validator:
                    raise DownloadError(
                        "Please replace the link if the downloading address does not confirm the remaining files."
                    )
