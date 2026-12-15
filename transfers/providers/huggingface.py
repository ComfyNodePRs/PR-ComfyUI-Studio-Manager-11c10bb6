"""Download from Hugging Face or its anonymous mirror through the Hub client."""

import inspect
from pathlib import Path

from .common import HF_ENDPOINT, HF_MIRROR_ENDPOINT


def download(source, token, work, progress):
    from huggingface_hub import hf_hub_download

    endpoint = source.endpoint
    if endpoint == HF_MIRROR_ENDPOINT:
        from huggingface_hub import get_hf_file_metadata, hf_hub_url

        url = hf_hub_url(
            source.repo,
            source.filename,
            revision=source.revision,
            endpoint=endpoint,
        )
        metadata = get_hf_file_metadata(url, token=False, endpoint=endpoint)
        # The mirror redirects some regions to the official Hub. The SDK expects
        # an immutable revision in the first HEAD response, even on a redirect.
        if not metadata.commit_hash and metadata.location.startswith(HF_ENDPOINT + "/"):
            endpoint = HF_ENDPOINT

    options = {}
    if "tqdm_class" in inspect.signature(hf_hub_download).parameters:
        from tqdm.auto import tqdm

        class ProgressBar(tqdm):
            def display(self, *args, **kwargs):
                pass  # The ComfyUI task list displays progress.

            def update_transfer(self, *args, **kwargs):
                pass  # Xet reports network transfer and reconstructed file bytes separately.

            def update(self, n=1):
                result = super().update(n)
                progress(int(self.n), int(self.total) if self.total else None)
                return result

        options["tqdm_class"] = ProgressBar
    return Path(
        hf_hub_download(
            repo_id=source.repo,
            filename=source.filename,
            revision=source.revision,
            local_dir=work,
            # Mirror requests are public. The saved token belongs to the official Hub.
            token=(token or False) if source.endpoint == HF_ENDPOINT else False,
            endpoint=endpoint,
            **options,
        )
    )
