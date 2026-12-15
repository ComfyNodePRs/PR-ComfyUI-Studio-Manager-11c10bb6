"""Parse supported links and keep resumable transfers' metadata consistent."""

import json
import os
import re
import tempfile
from dataclasses import dataclass
from pathlib import Path, PureWindowsPath
from urllib.parse import parse_qs, unquote, urlsplit

HF_ENDPOINT = "https://huggingface.co"
HF_MIRROR_ENDPOINT = "https://hf-mirror.com"
HF_ENDPOINTS = {
    "huggingface.co": HF_ENDPOINT,
    "hf.co": HF_ENDPOINT,
    "hf-mirror.com": HF_MIRROR_ENDPOINT,
}


class DownloadError(ValueError):
    """A message safe to show in the download list."""


@dataclass(frozen=True)
class Source:
    provider: str
    filename: str
    repo: str = ""
    revision: str = ""
    endpoint: str = ""


def _remote_path(path):
    if (
        not path
        or "\\" in path
        or any(
            part in ("", ".", "..")
            or PureWindowsPath(part).drive
            or any(ord(c) < 32 for c in part)
            for part in path.split("/")
        )
    ):
        raise DownloadError("The file path in the link is invalid.")
    return path


def parse_source(url):
    if not isinstance(url, str) or len(url) > 16384:
        raise DownloadError("Enter a valid download link.")
    try:
        parsed = urlsplit(url.strip())
        host = parsed.hostname or ""
        port = parsed.port
    except ValueError:
        raise DownloadError("Enter a valid download link.") from None
    if (
        parsed.scheme not in ("http", "https")
        or not host
        or parsed.username is not None
    ):
        raise DownloadError("Use a file link starting with http or https.")

    host = host.removeprefix("www.")
    hf = host in HF_ENDPOINTS
    ms = host in ("modelscope.cn", "modelscope.ai")
    if not (hf or ms):
        return Source("http", unquote(parsed.path.rsplit("/", 1)[-1]))
    if port not in (None, 80, 443):
        raise DownloadError("Use the official file link of the model platform.")

    parts = [unquote(part) for part in parsed.path.lstrip("/").split("/")]
    query = parse_qs(parsed.query)
    if (
        ms
        and parts[:3] == ["api", "v1", "models"]
        and len(parts) == 6
        and parts[-1] == "repo"
    ):
        repo_parts = parts[3:5]
        filename = query.get("FilePath", [""])[0]
        revision = query.get("Revision", ["master"])[0]
    else:
        if ms and parts[:1] == ["models"]:
            parts = parts[1:]
        if len(parts) < 4:
            raise DownloadError("Please copy a link to a file in the repository.")
        prefix = (
            1
            if hf
            and parts[1] in ("resolve", "blob")
            and parts[2] not in ("resolve", "blob")
            else 2
        )
        repo_parts, rest = parts[:prefix], parts[prefix:]
        if ms and rest[:2] == ["file", "view"]:
            rest = rest[1:]
        if len(rest) < 2 or rest[0] not in (
            ("resolve", "blob", "view") if ms else ("resolve", "blob")
        ):
            raise DownloadError("Please copy a link to a file in the repository.")
        revision = rest[1]
        filename = "/".join(rest[2:]) or (query.get("fileName", [""])[0] if ms else "")
    if not all(
        re.fullmatch(r"[\w.-]+", part) and part not in (".", "..")
        for part in repo_parts
    ):
        raise DownloadError("The link contains an invalid repository name.")
    _remote_path(revision)
    return Source(
        "huggingface" if hf else "modelscope",
        _remote_path(filename),
        "/".join(repo_parts),
        revision,
        HF_ENDPOINTS[host] if hf else f"https://{host}",
    )


def save_json(path, data):
    fd, name = tempfile.mkstemp(dir=path.parent)
    temp = Path(name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(data, stream, ensure_ascii=False)
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)
