import hashlib
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import types
import unittest
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import Mock, patch

from studio_manager.storage.library import Library
from studio_manager.transfers import providers, worker
from studio_manager.transfers.manager import TransferManager


class DownloadTests(unittest.TestCase):
    def setUp(self):
        self.base = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.models = self.base / "models"
        (self.models / "loras").mkdir(parents=True)
        self.library = Library(self.models)
        self.token = Mock(return_value="private-test-token")
        self.manager = self.new_manager()

    def new_manager(self):
        manager = TransferManager(self.library, self.token, self.base / "private")

        def stop_active():
            for task in manager.list():
                if task["status"] in ("queued", "running", "stopping"):
                    manager.stop(task["id"])

        self.addCleanup(stop_active)
        return manager

    def finish(self, task, status, manager=None):
        manager = manager or self.manager
        deadline = time.monotonic() + 6
        while time.monotonic() < deadline:
            current = next(item for item in manager.list() if item["id"] == task["id"])
            if current["status"] in ("completed", "failed", "stopped"):
                self.assertEqual(current["status"], status, current["error"])
                return current
            time.sleep(0.01)
        self.fail("Download did not finish")

    def test_platform_links_and_paths(self):
        examples = [
            (
                "https://huggingface.co/Team/model/blob/tag/a%20b/m.bin?download=true",
                "huggingface",
                "a b/m.bin",
                "tag",
            ),
            (
                "https://modelscope.cn/models/Team/model/file/view/v2?fileName=sub%2Fm.bin",
                "modelscope",
                "sub/m.bin",
                "v2",
            ),
            (
                "https://modelscope.cn/models/Team/model/file/view/v2/sub/m.bin",
                "modelscope",
                "sub/m.bin",
                "v2",
            ),
            (
                "https://modelscope.cn/api/v1/models/Team/model/repo?FilePath=a%2Fm.bin&Revision=v3",
                "modelscope",
                "a/m.bin",
                "v3",
            ),
            (
                "https://modelscope.ai/models/Team/model/resolve/master/m.bin",
                "modelscope",
                "m.bin",
                "master",
            ),
            ("https://modelscope.cn.example/a/m.bin", "http", "m.bin", ""),
            ("https://hf-mirror.com.example/a/m.bin", "http", "m.bin", ""),
        ]
        for url, provider, filename, revision in examples:
            with self.subTest(url=url):
                source = providers.parse_source(url)
                self.assertEqual(
                    (source.provider, source.filename, source.revision),
                    (provider, filename, revision),
                )
        for url in (
            "file:///tmp/a",
            "https://modelscope.cn/models/t/m/file/view/master",
            "https://modelscope.cn/models/t/m/file/view",
            "https://huggingface.co/t/m/tree/main",
            "https://huggingface.co/t/m/resolve/main/%2E%2E/secrets",
        ):
            with self.subTest(url=url), self.assertRaises(ValueError):
                self.manager.download(url, "models")

    def test_mirror_uses_huggingface_sdk_and_mirror_endpoint(self):
        fetch = Mock(return_value=str(self.base / "weights.bin"))
        mirror = "https://hf-mirror.com"
        official = "https://huggingface.co"
        resolve_path = "/team/model/resolve/v2/sub/weights.bin"
        metadata = Mock()
        sdk = types.SimpleNamespace(
            hf_hub_download=fetch,
            hf_hub_url=Mock(return_value=mirror + resolve_path),
            get_hf_file_metadata=metadata,
        )
        with patch.dict(sys.modules, huggingface_hub=sdk):
            for scheme, action, redirect in (
                ("http", "blob", False),
                ("https", "resolve", True),
            ):
                with self.subTest(scheme=scheme):
                    endpoint = official if redirect else mirror
                    metadata.return_value = types.SimpleNamespace(
                        location=endpoint + resolve_path,
                        commit_hash=None if redirect else "a" * 40,
                    )
                    url = f"{scheme}://hf-mirror.com/team/model/{action}/v2/sub/weights.bin?download=true"
                    source = providers.parse_source(url)
                    self.assertEqual(source.provider, "huggingface")
                    providers.transfer(url, self.base, "official-token", Mock())
                    sdk.hf_hub_url.assert_called_with(
                        "team/model", "sub/weights.bin", revision="v2", endpoint=mirror
                    )
                    metadata.assert_called_with(
                        mirror + resolve_path, token=False, endpoint=mirror
                    )
                    fetch.assert_called_with(
                        repo_id="team/model",
                        filename="sub/weights.bin",
                        revision="v2",
                        local_dir=self.base,
                        token=False,
                        endpoint=endpoint,
                    )

    def fake_sdks(self, body):
        """Run the SDK doubles in the same child process as real providers."""
        folder = self.base / "sdk"
        folder.mkdir()
        (folder / "stub_transport.py").write_text(body)
        (folder / "huggingface_hub.py").write_text(
            "from stub_transport import fetch\n"
            "def hf_hub_download(**kw):\n"
            "    return fetch(kw['local_dir'], kw['filename'], kw['token'], kw['revision'], None)\n"
        )
        (folder / "modelscope_hub.py").write_text(
            "from stub_transport import fetch\n"
            "class HubApi:\n"
            "    def __init__(self, token, endpoint):\n"
            "        self.token = token\n"
            "        self.legacy = self.downloader = self\n"
            "    def list_repo_files(self, **kw):\n"
            "        return [{'Path':'folder/model.bin','Size':5,'Revision':'a'*40,'Sha256':'b'*64}]\n"
            "    def download_file(self, **kw):\n"
            "        return fetch(kw['local_dir'], kw['file_path'], self.token, kw['revision'], kw['expected_sha256'])\n"
        )
        self.enterContext(
            patch.dict(
                os.environ,
                {
                    "PYTHONPATH": os.pathsep.join(
                        [str(folder), os.environ.get("PYTHONPATH", "")]
                    )
                },
            )
        )
        return folder

    def test_sdk_dispatch_and_private_credentials(self):
        sdk = self.fake_sdks(r"""from pathlib import Path
import json
def fetch(stage, name, token, revision, checksum):
    with Path(__file__).with_name('calls').open('a') as log:
        log.write(json.dumps([name, token, revision, checksum]) + '\n')
    target = Path(stage) / name
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(b'model')
    return target
""")
        for host, name in [
            ("huggingface.co", "hf"),
            ("modelscope.cn/models", "ms"),
        ]:
            url = f"https://{host}/team/repo/resolve/v1/folder/model.bin?secret=private-url"
            task = self.manager.download(url, "models", "loras", name, hashlib.sha256(b"model").hexdigest())
            result = self.finish(task, "completed")
            self.assertNotIn("private", json.dumps(result))
            self.assertEqual((self.models / "loras" / name).read_bytes(), b"model")
        calls = [json.loads(line) for line in (sdk / "calls").read_text().splitlines()]
        self.assertEqual(
            calls,
            [
                ["folder/model.bin", "private-test-token", "v1", None],
                ["folder/model.bin", "private-test-token", "a" * 40, "b" * 64],
            ],
        )
        self.assertFalse(list(self.manager.store.directory.glob("*.json")))
        self.assertFalse(list(self.models.glob(".studio-download-*")))

    def test_catalog_digest_mismatch_prevents_publication(self):
        self.fake_sdks("""from pathlib import Path
def fetch(stage, name, token, revision, checksum):
    path = Path(stage) / name
    path.write_bytes(b'incomplete model')
    return path
""")
        task = self.manager.download("https://huggingface.co/team/repo/resolve/main/model.bin", "models", sha256="0" * 64)
        result = self.finish(task, "failed")
        self.assertIn("does not match", result["error"])
        self.assertFalse((self.models / "model.bin").exists())

    def test_anonymous_download_retry_and_archive_skip_provider_tokens(self):
        mirror = "https://hf-mirror.com/team/repo/resolve/v1/model.bin?key=private-url"
        archive = "https://huggingface.co/team/repo/resolve/v1/voice.zip"
        requests = []

        def fetch(_worker, url, work, token, progress, *, direct, **kwargs):
            requests.append((url, token, direct))
            if len(requests) == 1:
                raise RuntimeError(url)
            path = work / "payload"
            if url == archive:
                with zipfile.ZipFile(path, "w") as package:
                    package.writestr("weight.bin", b"audio")
            else:
                path.write_bytes(b"model")
            return path

        with patch.object(worker.TransferWorker, "run", fetch):
            task = self.manager.download(mirror, "models", anonymous=True)
            self.assertNotIn("private-url", json.dumps(self.finish(task, "failed")))
            restored = self.new_manager()
            self.assertEqual(restored.get(task["id"])["provider"], "http")
            self.finish(restored.retry(task["id"]), "completed", restored)
            task = self.manager.install(
                "models", "Voice", [["weight.bin"]], url=archive, anonymous=True
            )
            self.finish(task, "completed")
        self.assertEqual(
            requests, [(url, None, True) for url in (mirror, mirror, archive)]
        )
        self.token.assert_not_called()
        self.assertEqual((self.models / "model.bin").read_bytes(), b"model")
        self.assertEqual((self.models / "Voice/weight.bin").read_bytes(), b"audio")

    def test_discard_and_bad_manifest_isolation(self):
        with patch.object(
            worker.TransferWorker, "run", side_effect=RuntimeError("private-url")
        ):
            task = self.manager.download(
                "https://example.org/a.bin?sig=private-url", "models"
            )
            self.assertNotIn("private-url", json.dumps(self.finish(task, "failed")))
        (self.manager.store.directory / ("a" * 32 + ".json")).write_text("{")
        (self.manager.store.directory / ("b" * 32 + ".json")).write_text("[]")
        restored = self.new_manager()
        self.assertEqual([t["id"] for t in restored.list()], [task["id"]])
        restored.discard(task["id"])
        self.assertFalse(restored.list())
        self.assertFalse((self.models / (".studio-download-" + task["id"])).exists())
        self.assertFalse((restored.store.directory / (task["id"] + ".json")).exists())

    def test_discard_after_original_drive_is_unregistered(self):
        path = self.manager.store.directory / ("c" * 32 + ".json")
        path.parent.mkdir(parents=True)
        path.write_text(
            json.dumps(
                {
                    "root": "unmounted",
                    "path": "",
                    "url": "https://example.org/model.bin",
                    "name": "model.bin",
                }
            )
        )
        restored = self.new_manager()
        self.assertFalse(restored.discard(path.stem))
        self.assertFalse(restored.list())
        self.assertFalse(path.exists())

    def test_modelscope_resume_tracks_the_remote_revision(self):
        api = Mock()
        stages = []
        filename = "weights.bin"
        first, second = "a" * 40, "b" * 40
        api.return_value.legacy.list_repo_files.side_effect = [
            [{"Path": filename, "Revision": revision}]
            for revision in (first, first, second)
        ]

        def download(**options):
            stage = options["local_dir"]
            stage.mkdir(exist_ok=True)
            partial = stage / "weights.bin.incomplete"
            stages.append(stage)
            if len(stages) == 1:
                partial.write_bytes(b"partial")
                raise RuntimeError("interrupted")
            if len(stages) == 2:
                self.assertEqual(partial.read_bytes(), b"partial")
                raise RuntimeError("interrupted again")
            self.assertFalse(partial.exists())
            self.assertFalse(stages[0].exists())
            output = stage / filename
            output.write_bytes(b"updated model")
            return output

        api.return_value.downloader.download_file.side_effect = download
        with patch.dict(sys.modules, modelscope_hub=types.SimpleNamespace(HubApi=api)):
            url = "https://modelscope.cn/models/team/repo/resolve/master/weights.bin"
            work = self.base / "work"
            work.mkdir()
            for _ in range(2):
                with self.assertRaises(RuntimeError):
                    providers.transfer(url, work, "token", Mock())
            final = providers.transfer(url, work, "token", Mock())
        self.assertEqual(stages[0], stages[1])
        self.assertNotEqual(stages[0], stages[2])
        self.assertEqual(final.read_bytes(), b"updated model")

    def test_destination_changed_before_publish(self):
        for collision in ("new-file", "replaced-directory"):
            with self.subTest(collision=collision):
                self.check_destination_change(collision)

    def check_destination_change(self, collision):
        ready, resume = threading.Event(), threading.Event()
        folder = self.models / collision
        folder.mkdir()

        def download(_worker, url, work, token, progress, **kwargs):
            ready.set()
            self.assertTrue(resume.wait(5))
            file = work / "data"
            file.write_bytes(b"new")
            return file

        with patch.object(worker.TransferWorker, "run", download):
            task = self.manager.download(
                "https://example.org/item.bin", "models", collision
            )
            try:
                self.assertTrue(ready.wait(5))
                with self.assertRaises(FileExistsError):
                    self.manager.download(
                        "https://example.org/item.bin", "models", collision
                    )
                if collision == "new-file":
                    (folder / "item.bin").write_bytes(b"original")
                else:
                    folder.rename(folder.with_suffix(".previous"))
                    folder.mkdir()
            finally:
                resume.set()
            self.finish(task, "failed")
        if collision == "new-file":
            self.assertEqual((folder / "item.bin").read_bytes(), b"original")
        else:
            self.assertFalse((folder / "item.bin").exists())

    def test_stop_blocked_http_then_resume_after_restart(self):
        self.check_stopped_http(bundle=False)

    def test_stop_verified_bundle_then_resume_only_missing_bytes_after_restart(self):
        self.check_stopped_http(bundle=True)

    def check_stopped_http(self, *, bundle):
        prefix = b"a" * (256 * 1024)
        rest = b"remaining bytes"
        config = b"{}"
        config_requests = []
        requested = []
        streaming = threading.Event()
        disconnect = threading.Event()

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                if self.path == "/config":
                    config_requests.append(self.path)
                    self.send_response(200)
                    self.send_header("Content-Length", str(len(config)))
                    self.end_headers()
                    self.wfile.write(config)
                    return
                offset = self.headers.get("Range")
                requested.append(offset)
                count = len(prefix) + len(rest)
                self.send_response(206 if offset else 200)
                self.send_header("Content-Length", str(len(rest) if offset else count))
                if offset:
                    self.send_header(
                        "Content-Range", f"bytes {len(prefix)}-{count - 1}/{count}"
                    )
                self.send_header("ETag", '"stable"')
                self.end_headers()
                self.wfile.write(rest if offset else prefix)
                if not offset:
                    streaming.set()
                    # Leave the HTTP read blocked until the client really closes its socket.
                    self.connection.settimeout(5)
                    if self.connection.recv(1) == b"":
                        disconnect.set()

        with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
            thread = threading.Thread(
                target=server.serve_forever, kwargs={"poll_interval": 0.01}
            )
            thread.start()
            try:
                host = f"http://127.0.0.1:{server.server_port}"
                url = host + "/file.bin?key=private-url"
                total = len(prefix) + len(rest)
                target = self.models / "file.bin"
                if bundle:
                    total += len(config)
                    target = self.models / "TTS/Voice/speech/file.bin"
                    files = {"config.json": host + "/config", "speech/file.bin": url}
                    task = self.manager.install(
                        "models",
                        "TTS/Voice",
                        [[name] for name in files],
                        files=files,
                        anonymous=True,
                        size_bytes=total,
                        hashes={
                            "config.json": hashlib.sha256(config).hexdigest(),
                            "speech/file.bin": hashlib.sha256(
                                prefix + rest
                            ).hexdigest(),
                        },
                    )
                    self.assertEqual(task["total"], total)
                else:
                    task = self.manager.download(url, "models")
                ident = task["id"]
                work = self.models / (".studio-download-" + ident)
                self.assertTrue(streaming.wait(5))
                deadline = time.monotonic() + 5
                while time.monotonic() < deadline:
                    partial = next(work.rglob("model.part"), None)
                    if partial and partial.stat().st_size == len(prefix):
                        break
                    time.sleep(0.01)
                else:
                    self.fail("The HTTP download did not start")
                self.assertEqual(self.manager.stop(ident)["status"], "stopped")
                self.assertTrue(disconnect.wait(1))
                self.assertFalse(target.exists())
                if bundle:
                    self.assertFalse((self.models / "TTS/Voice").exists())
                    (work / "unlisted.bin").write_bytes(b"unexpected")
                restored = self.new_manager()
                stopped = restored.get(ident)
                self.assertEqual(stopped["status"], "stopped")
                self.assertEqual(stopped["actions"], ["retry", "discard"])
                self.assertNotIn("private-url", json.dumps(stopped))
                self.assertGreater(stopped["received"], len(config))
                self.assertEqual(stopped["total"], total)
                done = self.finish(restored.retry(ident), "completed", restored)
                self.assertEqual((done["received"], done["total"]), (total, total))
                self.assertFalse(work.exists())
                self.assertFalse(restored.store.manifest(ident).exists())
                restored.discard(ident)
                self.assertFalse(restored.list())
                if bundle:
                    self.assertEqual(config_requests, ["/config"])
                    self.assertEqual(
                        (target.parent.parent / "config.json").read_bytes(), config
                    )
                    self.assertFalse((target.parent.parent / "unlisted.bin").exists())
                received = target.read_bytes()
                self.assertEqual(
                    hashlib.sha256(received).digest(),
                    hashlib.sha256(prefix + rest).digest(),
                )
                self.assertEqual(requested, [None, f"bytes={len(prefix)}-"])
            finally:
                server.shutdown()
                thread.join()

    def test_discard_failed_bundle_removes_partial_files_and_private_journal(self):
        def fail(_worker, url, work, *args, **kwargs):
            (work / "model.part").write_bytes(b"partial")
            raise RuntimeError(url)

        with patch.object(worker.TransferWorker, "run", fail):
            task = self.manager.install(
                "models",
                "TTS/Voice",
                [["file.bin"]],
                files={"file.bin": "https://example.org/file.bin?key=private-url"},
                hashes={"file.bin": "0" * 64},
            )
            result = self.finish(task, "failed")
        self.assertNotIn("private-url", json.dumps(result))
        self.assertEqual(result["actions"], ["retry", "discard"])
        work = self.manager.store.workspace(task)
        self.assertTrue(list(work.rglob("model.part")))
        self.assertTrue(self.manager.discard(task["id"]))
        self.assertFalse(work.exists())
        self.assertFalse(self.manager.store.manifest(task["id"]).exists())

    def test_worker_drops_connection_when_comfy_exits(self):
        connected, closed = threading.Event(), threading.Event()

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                connected.set()
                self.connection.settimeout(6)
                if self.connection.recv(1) == b"":
                    closed.set()

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.addCleanup(server.server_close)
        thread = threading.Thread(
            target=server.serve_forever, kwargs={"poll_interval": 0.01}
        )
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(server.shutdown)
        code = """import sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from studio_manager.transfers.manager import TransferManager
from studio_manager.storage.library import Library
library = Library(Path(sys.argv[2]) / 'models')
manager = TransferManager(library, lambda _: None, Path(sys.argv[2]) / 'private')
manager.download(sys.argv[3], 'models')
sys.stdin.buffer.read(1)
"""
        url = f"http://127.0.0.1:{server.server_port}/pending.bin"
        for forced in (False, True):
            with self.subTest(forced=forced):
                connected.clear()
                closed.clear()
                process = subprocess.Popen(
                    [
                        sys.executable,
                        "-c",
                        code,
                        str(Path(__file__).resolve().parent),
                        str(self.base),
                        url,
                    ],
                    stdin=subprocess.PIPE,
                )
                try:
                    self.assertTrue(connected.wait(5))
                    if forced:
                        process.kill()
                    else:
                        process.stdin.close()
                    process.wait(timeout=3)
                    self.assertTrue(closed.wait(2))
                    restored = self.new_manager()
                    (task,) = restored.list()
                    self.assertEqual(task["status"], "stopped")
                    self.assertTrue(restored.discard(task["id"]))
                finally:
                    process.stdin.close()
                    process.kill()
                    process.wait()

    def test_stop_and_discard_blocking_sdks_and_queued_task(self):
        sdk = self.fake_sdks("""from pathlib import Path
import threading, time
def fetch(stage, name, token, revision, checksum):
    target = Path(stage) / 'transfer.incomplete'
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(b'partial')
    marker = Path(__file__).with_name('ms' if checksum else 'hf')
    marker.write_text(str(target))
    thread = threading.Thread(target=lambda: time.sleep(20))
    thread.start()
    thread.join()
    return target
""")
        hf = self.manager.download(
            "https://huggingface.co/team/repo/blob/v1/folder/model.bin",
            "models",
            name="hf.bin",
        )
        ms = self.manager.download(
            "https://modelscope.cn/models/team/repo/resolve/v1/folder/model.bin",
            "models",
            name="ms.bin",
        )
        try:
            for name in ("hf", "ms"):
                deadline = time.monotonic() + 5
                while not (sdk / name).exists() and time.monotonic() < deadline:
                    time.sleep(0.01)
                self.assertTrue((sdk / name).exists())
            queued = self.manager.download("https://example.org/queued.bin", "models")
            self.assertEqual(queued["status"], "queued")
            self.assertEqual(self.manager.stop(queued["id"])["status"], "stopped")
            self.assertEqual(self.manager.retry(queued["id"])["status"], "queued")
            self.manager.discard(queued["id"])
            self.assertFalse(
                (self.models / (".studio-download-" + queued["id"])).exists()
            )

            before = time.monotonic()
            self.assertEqual(self.manager.stop(hf["id"])["status"], "stopped")
            self.manager.discard(ms["id"])
            self.assertLess(time.monotonic() - before, 3)
            self.assertTrue(Path((sdk / "hf").read_text()).is_file())
            self.assertFalse(Path((sdk / "ms").read_text()).exists())
            self.assertFalse((self.models / "ms.bin").exists())
            self.assertFalse((self.models / "hf.bin").exists())
            self.assertEqual([t["id"] for t in self.manager.list()], [hf["id"]])
            self.manager.discard(hf["id"])
            self.assertFalse(self.manager.list())
            self.assertFalse(list(self.models.glob(".studio-download-*")))
            self.assertFalse(list(self.manager.store.directory.glob("*.json")))
        finally:
            for item in self.manager.list():
                self.manager.discard(item["id"])

    def test_http_interrupted_then_retry(self):
        old = b"a" * (128 * 1024) + b"old ending"
        new = b"b" * len(old)
        for mode in (
            "range",
            "ignores-range",
            "invalid-range",
            "stale-range",
            "no-validator",
            "changed-etag",
            "changed-length",
            "capped-range",
        ):
            with self.subTest(mode=mode):
                self.check_http_retry(mode, old, new)

    def check_http_retry(self, mode, old, new):
        request_headers = []

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                request_headers.append(dict(self.headers))
                first = len(request_headers) == 1
                offset = 128 * 1024
                if first:
                    status, body, size = 200, old[:offset], len(old)
                elif mode == "stale-range" and self.headers.get("Range"):
                    status, body, size = 416, b"", 0
                elif mode in (
                    "changed-etag",
                    "changed-length",
                    "capped-range",
                ) and self.headers.get("Range"):
                    offset = int(
                        self.headers["Range"].removeprefix("bytes=").removesuffix("-")
                    )
                    body = (
                        old[offset : offset + 3]
                        if mode == "capped-range"
                        else new[offset:]
                    )
                    status, size = 206, len(body)
                elif mode in ("range", "invalid-range"):
                    status, body, size = 206, old[offset:], len(old) - offset
                else:
                    status, body, size = 200, new, len(new)
                self.send_response(status)
                if status == 206:
                    start = 1 if mode == "invalid-range" else offset
                    total = len(old) + (mode == "changed-length")
                    self.send_header(
                        "Content-Range",
                        f"bytes {start}-{offset + size - 1}/{total}",
                    )
                if mode != "no-validator":
                    self.send_header(
                        "ETag",
                        '"v1"'
                        if first or (status == 206 and mode != "changed-etag")
                        else '"v2"',
                    )
                self.send_header("Content-Length", str(size))
                self.end_headers()
                self.wfile.write(body)
                self.close_connection = True

        with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
            thread = threading.Thread(
                target=server.serve_forever, kwargs={"poll_interval": 0.01}
            )
            thread.start()
            try:
                with patch.dict(
                    os.environ,
                    {"NO_PROXY": "127.0.0.1", "no_proxy": "127.0.0.1"},
                ):
                    url = f"http://127.0.0.1:{server.server_port}/{mode}.bin?signature=private-url"
                    task = self.manager.download(url, "models")
                    self.finish(task, "failed")
                    self.assertFalse((self.models / task["name"]).exists())
                    recovered = self.new_manager()
                    recovered.retry(task["id"])
                    failed = mode == "invalid-range"
                    self.finish(task, "failed" if failed else "completed", recovered)
                    final = self.models / task["name"]
                    if failed:
                        self.assertFalse(final.exists())
                    else:
                        self.assertEqual(
                            final.read_bytes(),
                            old if mode in ("range", "capped-range") else new,
                        )
                    recovered.discard(task["id"])
            finally:
                server.shutdown()
                thread.join()
        if mode == "no-validator":
            self.assertNotIn("Range", request_headers[1])
        else:
            self.assertEqual(request_headers[1].get("Range"), f"bytes={128 * 1024}-")
            self.assertEqual(request_headers[1].get("If-Range"), '"v1"')
        if mode in ("stale-range", "changed-length", "changed-etag"):
            self.assertNotIn("Range", request_headers[2])
        self.token.assert_not_called()


if __name__ == "__main__":
    unittest.main()
