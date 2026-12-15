"""Cross-operation contracts exercised against local HTTP fixtures only."""

import asyncio
import errno
import io
import json
import shutil
import tempfile
import threading
import unittest
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer
from studio_manager.routes import register_routes
from studio_manager.storage.publisher import FilePublisher
from studio_manager.transfers.worker import TransferWorker

API = "/studio-manager/transfers"
FOLDER = {"root": "models", "path": "TTS/Voice"}
FILE = {**FOLDER, "kind": "upload", "name": "weight.bin"}
PACKAGE = {**FOLDER, "kind": "install", "core": json.dumps([["weight.bin"]])}


def archive():
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w") as package:
        package.writestr("config.json", b"{}")
        package.writestr("weight.bin", b"package")
    return data.getvalue()


class TransferTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.models = root / "models"
        self.folder = self.models / FOLDER["path"]
        self.folder.mkdir(parents=True)
        paths = SimpleNamespace(
            __file__=str(root / "folder_paths.py"),
            models_dir=self.models,
            folder_names_and_paths={},
            get_system_user_directory=lambda name: root / name,
        )
        routes = web.RouteTableDef()
        register_routes(routes, paths)
        app = web.Application()
        app.add_routes(routes)
        self.client = await self.enterAsyncContext(TestClient(TestServer(app)))

    async def task(self, key, status, minimum=0):
        async with asyncio.timeout(5):
            while True:
                result = await self.client.get(f"{API}/{key}")
                if result.status == 200:
                    task = (await result.json())["task"]
                    if task["status"] == status and task["received"] >= minimum:
                        return task
                await asyncio.sleep(0.01)

    async def pause_upload(self, params, key="a" * 32):
        resume = asyncio.Event()
        body = archive() if params["kind"] == "install" else b"new model"

        async def chunks():
            yield body[:3]
            await resume.wait()
            yield body[3:]

        response = asyncio.create_task(
            self.client.post(API, params={**params, "id": key}, data=chunks())
        )
        self.addCleanup(resume.set)
        task = await self.task(key, "running", minimum=3)
        self.assertEqual(task["received"], 3)
        self.assertEqual(task["phase"], "upload")
        self.assertEqual(task["actions"], ["stop"])
        return resume, response

    async def test_install_excludes_both_writers_and_preserves_unrelated_upload(self):
        resume, response = await self.pause_upload(PACKAGE)
        try:
            upload = await self.client.post(API, params=FILE, data=b"other")
            self.assertEqual(upload.status, 409)
            self.assertIn("Another transfer", (await upload.json())["error"])
            with patch.object(TransferWorker, "run") as worker:
                download = await self.client.post(
                    API,
                    json={
                        **FOLDER,
                        "kind": "download",
                        "url": "https://example.invalid/config.json",
                    },
                )
                self.assertEqual(download.status, 409)
                worker.assert_not_called()
            outside = {**FILE, "path": "TTS"}
            uploaded = await self.client.post(API, params=outside, data=b"other")
            self.assertEqual((await uploaded.json())["task"]["status"], "completed")
            tasks = (await (await self.client.get(API)).json())["tasks"]
            self.assertEqual([t["kind"] for t in tasks], ["upload", "install"])
        finally:
            resume.set()
            self.assertEqual((await response).status, 200)
        completed = await self.task("a" * 32, "completed")
        self.assertEqual(completed["actions"], ["discard"])
        self.assertEqual((self.folder / "weight.bin").read_bytes(), b"package")
        self.assertEqual((self.folder.parent / "weight.bin").read_bytes(), b"other")

    async def test_upload_blocks_parent_rename_until_saved(self):
        cases = (
            (FILE, FOLDER["path"], b"new model"),
            ({**PACKAGE, "path": "TTS/Other"}, "TTS", b"package"),
        )
        for i, (params, parent, expected) in enumerate(cases):
            with self.subTest(kind=params["kind"]):
                key = str(i) * 32
                resume, response = await self.pause_upload(params, key)
                try:
                    moved = await self.client.post(
                        "/studio-manager/files/rename",
                        json={"root": "models", "path": parent, "name": "moved"},
                    )
                    self.assertEqual(moved.status, 409)
                finally:
                    resume.set()
                    self.assertEqual((await response).status, 200)
                await self.task(key, "completed")
                target = self.models / params["path"] / "weight.bin"
                self.assertEqual(target.read_bytes(), expected)
                self.assertFalse(list(self.models.rglob(".studio-*")))

    async def test_cancel_stalled_upload_releases_every_destination(self):
        for i, params in enumerate((FILE, PACKAGE)):
            key = str(i) * 32
            resume, response = await self.pause_upload(params, key)
            try:
                self.assertEqual(
                    (
                        await self.client.post(API, params=PACKAGE, data=archive())
                    ).status,
                    409,
                )
                stopped = await asyncio.wait_for(
                    self.client.post(f"{API}/{key}/stop"), 2
                )
                task = (await stopped.json())["task"]
                self.assertEqual(
                    (task["status"], task["actions"]), ("stopped", ["discard"])
                )
                self.assertEqual(
                    (await self.client.post(f"{API}/{key}/retry")).status, 400
                )
                self.assertEqual(list(self.folder.iterdir()), [])
            finally:
                resume.set()
                self.assertEqual((await response).status, 400)
            self.assertEqual(
                (await self.client.post(f"{API}/{key}/discard")).status, 200
            )
            self.assertEqual((await self.client.get(f"{API}/{key}")).status, 404)
        self.assertEqual(
            (await self.client.post(API, params=FILE, data=b"new")).status, 200
        )

    async def test_disconnected_upload_releases_active_and_queued_destinations(self):
        first, file = await self.pause_upload(FILE)
        second, bundle = await self.pause_upload(
            {**PACKAGE, "path": "TTS/Other"}, "b" * 32
        )
        try:
            key = "c" * 32
            blocked = asyncio.Event()

            async def chunks():
                yield b"partial"
                await blocked.wait()

            params = {**FILE, "id": key, "name": "queued.bin"}
            pending = asyncio.create_task(
                self.client.post(API, params=params, data=chunks())
            )
            await self.task(key, "queued")
            pending.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await pending
            await self.task(key, "failed")
            file.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await file
            await self.task("a" * 32, "failed")
            self.assertEqual(list(self.folder.iterdir()), [])
            for name in ("queued.bin", "weight.bin"):
                result = await self.client.post(
                    API, params={**FILE, "name": name}, data=b"replacement"
                )
                self.assertEqual(result.status, 200)
        finally:
            first.set()
            second.set()
            self.assertEqual((await bundle).status, 200)
            await self.task("b" * 32, "completed")

    async def test_external_write_during_install_rolls_back_files_already_merged(self):
        (self.folder / "config.json").write_bytes(b"old")
        resume, response = await self.pause_upload(PACKAGE)
        (self.folder / "weight.bin").write_bytes(b"external")
        resume.set()
        self.assertEqual((await response).status, 200)
        task = await self.task("a" * 32, "failed")
        self.assertIn("destination changed", task["error"])
        self.assertEqual((self.folder / "weight.bin").read_bytes(), b"external")
        self.assertEqual((self.folder / "config.json").read_bytes(), b"old")
        self.assertFalse(list(self.models.rglob(".studio-*")))

    async def test_mixed_queue_and_cancelling_queued_work(self):
        first, file = await self.pause_upload(FILE)
        second, bundle = await self.pause_upload(
            {**PACKAGE, "path": "TTS/Other"}, "b" * 32
        )
        try:
            with patch.object(TransferWorker, "run") as worker:
                result = await self.client.post(
                    API,
                    json={
                        "kind": "download",
                        "root": "models",
                        "url": "https://example.invalid/file.pt",
                    },
                )
                task = (await result.json())["task"]
                key = task["id"]
                self.assertEqual(task["status"], "queued")
                self.assertEqual(
                    (
                        await self.client.post(
                            API,
                            params={**FILE, "path": "", "name": "file.pt"},
                            data=b"x",
                        )
                    ).status,
                    409,
                )
                stopped = await self.client.post(f"{API}/{key}/stop")
                self.assertEqual(
                    (await stopped.json())["task"]["actions"], ["retry", "discard"]
                )
                self.assertEqual(
                    (await self.client.post(f"{API}/{key}/discard")).status, 200
                )
                worker.assert_not_called()
        finally:
            first.set()
            second.set()
            self.assertEqual((await file).status, 200)
            self.assertEqual((await bundle).status, 200)
        await self.task("b" * 32, "completed")

    async def test_duplicate_upload_id_and_invalid_payloads(self):
        key = "9" * 32
        original = await self.client.post(
            API, params={**FILE, "id": key}, data=b"saved"
        )
        self.assertEqual(original.status, 200)
        for bad in (key, "bad-id"):
            request = await self.client.post(
                API, params={**FILE, "name": "other.pt", "id": bad}, data=b"rejected"
            )
            self.assertEqual(request.status, 400)
        self.assertEqual((await self.client.post(API, json=FILE)).status, 400)
        self.assertEqual(
            (
                await self.client.post(
                    API, params={**FILE, "kind": "download"}, data=b"x"
                )
            ).status,
            400,
        )
        self.assertEqual((await self.client.post(f"{API}/{key}/discard")).status, 200)
        self.assertEqual([p.name for p in self.folder.iterdir()], ["weight.bin"])
        self.assertEqual((self.folder / "weight.bin").read_bytes(), b"saved")

    async def test_cross_disk_copy_does_not_block_browsing_or_allow_stop_during_publish(
        self,
    ):
        copy_started = threading.Event()
        resume = threading.Event()
        original_copy = shutil.copyfileobj

        def fetch(url, work, *args, **kwargs):
            source = work / "model"
            source.write_bytes(b"ready")
            return source

        def slow_copy(*args, **kwargs):
            copy_started.set()
            self.assertTrue(resume.wait(5))
            original_copy(*args, **kwargs)

        original_link = FilePublisher._link

        def cross_disk(publisher, source, *, staged=False):
            if not staged:
                raise OSError(errno.EXDEV, "another disk")
            return original_link(publisher, source, staged=True)

        with (
            patch.object(TransferWorker, "run", side_effect=fetch),
            patch.object(FilePublisher, "_link", cross_disk),
            patch.object(shutil, "copyfileobj", slow_copy),
        ):
            result = await self.client.post(
                API,
                json={
                    **FOLDER,
                    "kind": "download",
                    "url": "https://example.invalid/model.pt",
                },
            )
            key = (await result.json())["task"]["id"]
            try:
                self.assertTrue(await asyncio.to_thread(copy_started.wait, 3))
                task = await self.task(key, "running")
                self.assertEqual((task["phase"], task["actions"]), ("publish", []))
                self.assertEqual(
                    (await self.client.post(f"{API}/{key}/stop")).status, 400
                )
                files = await asyncio.wait_for(
                    self.client.get("/studio-manager/files", params=FOLDER), 2
                )
                self.assertEqual((await files.json())["entries"], [])
            finally:
                resume.set()
            await self.task(key, "completed")
        self.assertEqual((self.folder / "model.pt").read_bytes(), b"ready")
        self.assertFalse(list(self.models.rglob(".studio-*")))
