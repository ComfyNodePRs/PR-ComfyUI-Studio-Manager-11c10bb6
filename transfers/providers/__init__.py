"""Select the network client without loading its SDK at plugin startup."""
# ruff: noqa: N999 -- ComfyUI loads the parent package by its distribution name.

from . import http, huggingface, modelscope
from .common import DownloadError, parse_source, save_json

__all__ = ["DownloadError", "parse_source", "save_json", "transfer"]


def transfer(url, work, token, progress, *, direct=False):
    source = None if direct else parse_source(url)
    if source is None or source.provider == "http":
        return http.download(url, work, progress)
    if source.provider == "huggingface":
        return huggingface.download(source, token, work, progress)
    return modelscope.download(source, token, work, progress)
