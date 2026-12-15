"""Map a loader's category and search order to the file manager's locations."""

from pathlib import Path, PurePosixPath

from .library import registered_directories
from .media import component


class ModelCatalog:
    def __init__(self, library, folder_paths):
        self.library = library
        self.folder_paths = folder_paths

    @property
    def categories(self):
        categories = {}
        roots = sorted(
            self.library.roots(), key=lambda r: len(Path(r["path"]).parts), reverse=True
        )
        for group, path in registered_directories(self.folder_paths):
            if group == "tts":
                group = "TTS"
            for root in roots:
                if not path.is_relative_to(root["path"]):
                    continue
                prefix = path.relative_to(root["path"])
                relative = prefix.as_posix() if prefix.parts else ""
                location = {
                    "root": root["id"],
                    "path": relative,
                    "absolute": str(path),
                    "writable": self.library.is_writable(root["id"], relative),
                }
                locations = categories.setdefault(group, [])
                # Extra model paths can register the same directory under both spellings.
                if group == "TTS" and any(
                    path.samefile(loc["absolute"]) for loc in locations
                ):
                    break
                if location not in locations:
                    locations.append(location)
                break
        return categories

    def entries(self, group, *, folder=None, q="", folders_only=False):
        # Loader inventories need every model. The browser opens just one
        # directory unless a search spans all registered model locations.
        if folder:
            for part in folder.split("/"):
                component(part)
        search = q.strip().lower()
        recursive = folder is None or bool(search)
        entries = []
        for index, location in enumerate(self.categories[group]):
            base = location["path"]
            start = base
            if folder and not search:
                start = "/".join(filter(None, (base, folder)))
                try:
                    self.library.directory(location["root"], start, write=False)
                except (FileNotFoundError, NotADirectoryError, PermissionError):
                    # The same virtual directory may exist under a different root.
                    continue
                entries.append({
                    "path": folder, "index": index, "size": 0, "directory": True,
                    "writable": self.library.is_writable(location["root"], start),
                })
            pending = [start]
            while pending:
                directory = pending.pop()
                for entry in self.library.list(location["root"], directory):
                    if entry["name"].startswith("."):
                        continue
                    is_folder = entry["kind"] == "directory"
                    if is_folder and recursive:
                        pending.append(entry["path"])
                    if not is_folder and folders_only:
                        continue
                    elif entry["kind"] == "link" and not (
                        entry["broken"] or entry["is_file"]
                    ):
                        continue
                    relative = PurePosixPath(entry["path"]).relative_to(base).as_posix()
                    if search and (is_folder or search not in f"{group}/{relative}".lower()):
                        continue
                    item = {
                        "path": relative,
                        "index": index,
                        "size": entry["size"],
                        "directory": is_folder,
                        "writable": self.library.is_writable(
                            location["root"], entry["path"]
                        )
                        if is_folder
                        else entry["writable"],
                    }
                    if entry["kind"] == "link":
                        item["link_state"] = "broken" if entry["broken"] else "linked"
                    entries.append(item)
        return entries
