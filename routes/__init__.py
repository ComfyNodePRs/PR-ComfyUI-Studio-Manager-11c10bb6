"""Wire HTTP endpoints to one shared set of services per ComfyUI instance."""
# ruff: noqa: N999 -- ComfyUI loads the parent package by its distribution name.

from pathlib import Path
from threading import Lock

from ..storage.catalog import ModelCatalog
from ..storage.library import Library
from ..transfers.manager import TransferManager
from ..transfers.settings import TokenSettings
from . import files, instance, models, transfers


class StudioManager:
    def __init__(self, folder_paths):
        state_dir = Path(folder_paths.get_system_user_directory("studio_manager"))
        state_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.settings = TokenSettings(state_dir)
        self.library = Library.from_comfy(folder_paths)
        self.catalog = ModelCatalog(self.library, folder_paths)
        self.transfers = TransferManager(self.library, self.settings.get, state_dir)


def register_routes(routes, folder_paths):
    # Wait for other custom nodes to finish registering model directories.
    manager = None
    lock = Lock()

    def service():
        nonlocal manager
        with lock:
            if manager is None:
                manager = StudioManager(folder_paths)
            return manager

    instance.register(routes, folder_paths)
    files.register(routes, service, folder_paths)
    models.register(routes, service, folder_paths)
    transfers.register(routes, service)
