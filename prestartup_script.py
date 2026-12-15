"""Expose local speech models in the instance file browser."""

import logging
from pathlib import Path

import folder_paths

models = Path(folder_paths.models_dir) / "TTS"
folder_paths.add_model_folder_path("TTS", str(models))
try:
    models.mkdir(parents=True, exist_ok=True)
except OSError as exc:
    logging.getLogger(__name__).warning("Studio Manager: %s", exc)
