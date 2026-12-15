"""Associate the public AutoDL files selected by a workflow in one request."""

import os

from .library import AUTODL_DIRECTORY, validate_name
from .reservations import ReservationConflict


def _parts(value):
    if not isinstance(value, str) or not value:
        raise ValueError("Invalid model file path.")
    return [validate_name(part) for part in value.split("/")]


def link_public_models(library, files):
    if not isinstance(files, list) or len(files) > 256:
        raise ValueError("Select the model file that is required for the workflow.")
    requested = []
    for item in files:
        if not isinstance(item, dict) or "target" not in item:
            raise ValueError("Invalid model file path.")
        target = _parts(item.get("target"))
        if len(target) < 2:
            raise ValueError("Choose a destination file under a model category.")
        source = _parts(item["source"]) if item.get("source") is not None else None
        requested.append((target, source))

    result = {"linked": [], "existing": [], "unavailable": []}
    mount = AUTODL_DIRECTORY.resolve()
    with library.lock:
        for target, source in requested:
            name = "/".join(target)
            parent = "/".join(target[:-1])
            try:
                destination = library.directory("models", parent) / target[-1]
            except FileNotFoundError:
                destination = None
            if destination is not None and destination.is_file():
                result["existing"].append(name)
                continue
            if destination is not None and os.path.lexists(destination):
                raise FileExistsError(f"The name {name} is already in use.")

            original = mount.joinpath(*source) if source else None
            if original is None or not original.is_file():
                result["unavailable"].append(name)
                continue
            # Only follow public-mount aliases that refer back into the same mount.
            actual = original.resolve(strict=True)
            if not actual.is_relative_to(mount):
                raise PermissionError("This file is outside the public model library.")
            for part in actual.relative_to(mount).parts:
                validate_name(part)
            base = library.directory("models", write=False)
            library.check_write(base.joinpath(*target))
            if destination is None:
                for index, folder in enumerate(target[:-1]):
                    ancestor = "/".join(target[:index])
                    try:
                        library.mkdir("models", ancestor, folder)
                    except ReservationConflict:
                        raise
                    except FileExistsError:
                        library.directory("models", "/".join(target[: index + 1]))
            try:
                (library.directory("models", parent) / target[-1]).symlink_to(actual)
            except FileExistsError:
                if not (library.directory("models", parent) / target[-1]).is_file():
                    raise
                result["existing"].append(name)
            else:
                result["linked"].append(name)
    return result
