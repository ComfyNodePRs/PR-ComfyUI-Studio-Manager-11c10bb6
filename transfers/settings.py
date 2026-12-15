import json
import os
import tempfile
from pathlib import Path
from threading import Lock


class TokenSettings:
    providers = ("huggingface", "modelscope")

    def __init__(self, directory: Path):
        self.path = directory / "tokens.json"
        self._lock = Lock()

    def _read(self):
        try:
            with self.path.open(encoding="utf-8") as stream:
                data = json.load(stream)
        except FileNotFoundError:
            return {}
        except (UnicodeError, json.JSONDecodeError) as exc:
            raise OSError("Could not read the download settings.") from exc
        if not isinstance(data, dict) or any(
            not isinstance(value, str) for value in data.values()
        ):
            raise OSError("Could not read the download settings.")
        return data

    def get(self, provider):
        with self._lock:
            return self._read().get(provider)

    def _status(self, values):
        return {key: bool(values.get(key)) for key in self.providers}

    def status(self):
        with self._lock:
            return self._status(self._read())

    def update(self, changes):
        if changes.keys() - set(self.providers):
            raise ValueError("Select a valid download platform.")
        with self._lock:
            values = self._read()
            for key, value in changes.items():
                if not isinstance(value, str) or len(value) > 4096:
                    raise ValueError("Enter a valid access token.")
                value = value.strip()
                if value and (
                    not value.isascii() or not value.isprintable() or " " in value
                ):
                    raise ValueError("Access tokens contains invalid characters.")
                if value:
                    values[key] = value
                else:
                    values.pop(key, None)
            fd, filename = tempfile.mkstemp(dir=self.path.parent)
            temporary = Path(filename)
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as stream:
                    json.dump(values, stream)
                os.replace(temporary, self.path)
            finally:
                temporary.unlink(missing_ok=True)
            return self._status(values)
