import asyncio
import hashlib
import io
import json
import stat
import tarfile
import tempfile
import types
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer
from studio_manager.routes import register_routes
from studio_manager.speech.layout import PACKAGES
from studio_manager.transfers.extraction import relative_path


def packed(files, fmt="zip"):
    data = io.BytesIO()
    if fmt == "zip":
        with zipfile.ZipFile(data, "w") as archive:
            for name, contents in files.items():
                archive.writestr(name, contents)
    else:
        with tarfile.open(mode="w:gz", fileobj=data) as archive:
            for name, contents in files.items():
                item = tarfile.TarInfo(name)
                item.size = len(contents)
                archive.addfile(item, io.BytesIO(contents))
    return data.getvalue()


class ArchiveTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.base = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.models = self.base / "models"
        paths = types.SimpleNamespace(
            __file__=str(self.base / "folder_paths.py"),
            models_dir=self.models,
            folder_names_and_paths={},
            get_system_user_directory=lambda name: self.base / name,
        )
        routes = web.RouteTableDef()
        register_routes(routes, paths)
        app = web.Application()
        app.add_routes(routes)
        self.client = await self.enterAsyncContext(TestClient(TestServer(app)))
        self.api = "/studio-manager/transfers"
        self.data = {
            "kind": "install",
            "root": "models",
            "path": "tts/Example",
            "core": [["weight.bin", "model.bin"], ["speech/vae.pt"]],
        }
        self.files = {
            "official/repo-v2/weight.bin": b"new weight",
            "official/repo-v2/config.json": b"{}",
            "official/repo-v2/speech/vae.pt": b"vae",
        }
        self.target = self.models / self.data["path"]

    async def finished(self, response, expected="completed", phase="install"):
        body = await response.json()
        self.assertEqual(response.status, 200, body)
        task_id = body["task"]["id"]
        for _ in range(200):
            listing = await (await self.client.get(self.api)).json()
            task = next(t for t in listing["tasks"] if t["id"] == task_id)
            if task["status"] in ("completed", "failed", "stopped"):
                self.assertEqual(task["status"], expected, task)
                self.assertEqual(task["phase"], phase)
                self.assertFalse(list(self.models.rglob(".studio-archive-*")))
                return task
            await asyncio.sleep(0.01)
        self.fail("Archive installation did not finish")

    async def upload(self, content, *, preferred=None):
        query = self.data | {"core": json.dumps(self.data["core"])}
        if preferred is not None:
            query["preferred_subdirectories"] = json.dumps(preferred)
        return await self.client.post(self.api, params=query, data=content)

    async def test_upload_replaces_incomplete_weights_and_preserves_user_files(self):
        self.target.mkdir(parents=True)
        (self.target / "weight.bin").write_bytes(b"partial")
        (self.target / "notes.txt").write_bytes(b"user notes")
        await self.finished(await self.upload(packed(self.files)))
        self.assertEqual((self.target / "weight.bin").read_bytes(), b"new weight")
        self.assertEqual((self.target / "speech/vae.pt").read_bytes(), b"vae")
        self.assertEqual((self.target / "notes.txt").read_bytes(), b"user notes")
        self.assertFalse((self.target / "official").exists())

    async def test_qwen3_tts_archive_is_ready_in_the_model_folder(self):
        key = "qwen3_tts/Qwen3-TTS-12Hz-0.6B-Base"
        core = PACKAGES[key]["required_files"]
        self.data.update(path="TTS/" + key, core=core)
        files = {"snapshot/" + name: b"fixture" for group in core for name in group}
        await self.finished(await self.upload(packed(files)))
        reply = await self.client.get(
            "/studio-manager/voice-package", params={"directory": key}
        )
        self.assertEqual(reply.status, 200)
        info = await reply.json()
        self.assertTrue(info["ready"])
        self.assertEqual(Path(info["location"]), self.models / "TTS" / key)

    async def test_download_from_http_streams_and_installs(self):
        source = web.Application()
        contents = packed(
            self.files | {"other/weight.bin": b"other", "other/speech/vae.pt": b"other"}
        )

        async def send_archive(request):
            return web.Response(body=contents, content_type="application/octet-stream")

        source.router.add_get("/bundle", send_archive)
        server = await self.enterAsyncContext(TestServer(source))
        response = await self.client.post(
            self.api,
            json=self.data
            | {
                "url": str(server.make_url("/bundle")),
                "preferred_subdirectories": ["official/repo-v2"],
            },
        )
        task = await self.finished(response)
        self.assertEqual(task["received"], len(contents))
        self.assertEqual((self.target / "config.json").read_bytes(), b"{}")

    async def test_stop_interrupts_stalled_archive_download_and_releases_destination(self):
        source = web.Application()
        connected, release = asyncio.Event(), asyncio.Event()

        async def stalled(request):
            connected.set()
            await release.wait()
            return web.Response(body=b"")

        source.router.add_get("/bundle", stalled)
        server = await self.enterAsyncContext(TestServer(source))
        fields = self.data | {"url": str(server.make_url("/bundle"))}
        try:
            started = await (await self.client.post(self.api, json=fields)).json()
            await asyncio.wait_for(connected.wait(), 5)
            url = self.api + "/" + started["task"]["id"] + "/stop"
            await self.finished(await self.client.post(url), "stopped", "download")
            self.assertFalse(self.target.exists())
            await self.finished(await self.upload(packed(self.files)))
        finally:
            release.set()

    async def test_install_model_files_and_check_loader_readiness(self):
        key = "VoxCPM2"
        package = PACKAGES[key]
        names = [group[0] for group in package["required_files"]]
        source = web.Application()

        async def send_file(request):
            return web.Response(body=request.path.encode())

        source.router.add_get("/{name:.*}", send_file)
        server = await self.enterAsyncContext(TestServer(source))
        fields = {
            "kind": "install",
            "root": "models",
            "path": "TTS/" + key,
            "files": {name: str(server.make_url("/" + name)) for name in names},
            "core": package["required_files"],
        }
        task = await self.finished(
            await self.client.post(self.api, json=fields), phase="install"
        )
        self.assertEqual(task["received"], sum(len(name) + 1 for name in names))
        info = await (
            await self.client.get(
                "/studio-manager/voice-package", params={"directory": key}
            )
        ).json()
        self.assertTrue(info["ready"])
        for name in names:
            self.assertEqual((Path(info["location"]) / name).read_bytes(), ("/" + name).encode())

    async def test_bundle_checks_all_files_before_publishing(self):
        source = web.Application()

        async def send_file(request):
            return web.Response(body=request.path.encode())

        source.router.add_get("/{name:.*}", send_file)
        server = await self.enterAsyncContext(TestServer(source))
        names = ("weight.bin", "speech/vae.pt")
        files = {name: str(server.make_url("/" + name)) for name in names}
        hashes = {name: hashlib.sha256(("/" + name).encode()).hexdigest() for name in names}
        request = {**self.data, "files": files}
        for invalid in ({}, "missing", {"other": "0" * 64}, {**hashes, names[0]: "invalid"}):
            reply = await self.client.post(self.api, json={**request, "hashes": invalid})
            self.assertEqual(reply.status, 400)

        self.target.mkdir(parents=True)
        existing = self.target / names[0]
        existing.write_bytes(b"keep")
        wrong = {**hashes, names[1]: "0" * 64}
        await self.finished(
            await self.client.post(self.api, json={**request, "hashes": wrong}),
            "failed", "download",
        )
        self.assertEqual(existing.read_bytes(), b"keep")
        self.assertFalse((self.target / names[1]).exists())

        await self.finished(
            await self.client.post(self.api, json={**request, "hashes": hashes}), phase="install"
        )
        for name in names:
            self.assertEqual((self.target / name).read_bytes(), ("/" + name).encode())

    async def save_hub_tokens(self):
        tokens = {"huggingface": "private-hf", "modelscope": "private-ms"}
        saved = await self.client.post("/studio-manager/settings", json=tokens)
        self.assertEqual(await saved.json(), {key: True for key in tokens})

    async def test_bundle_proxy_preserves_urls_and_verifies_files_without_hub_tokens(self):
        await self.save_hub_tokens()
        paths = {
            "weight.bin": "/hg/team/voice/resolve/v1/weight.bin?download=true",
            "speech/vae.pt": (
                "/https://huggingface.co/team/voice/resolve/v1/speech/vae.pt"
                "?name=a%2Fb&download=true"
            ),
        }
        requests = []
        proxy = web.Application()
        nested = paths["speech/vae.pt"]

        async def send_file(request):
            requests.append((request.raw_path, request.headers.get("Authorization")))
            if request.raw_path == nested and len(requests) == 2:
                return web.Response(body=b"corrupt")
            return web.Response(body=request.raw_path.encode())

        proxy.router.add_get("/{path:.*}", send_file)
        server = await self.enterAsyncContext(TestServer(proxy))
        origin = str(server.make_url("/")).rstrip("/")
        files = {name: origin + path for name, path in paths.items()}
        hashes = {
            name: hashlib.sha256(path.encode()).hexdigest() for name, path in paths.items()
        }
        fields = self.data | {
            "files": files,
            "hashes": hashes,
            "anonymous": True,
            "size_bytes": sum(map(len, paths.values())),
        }
        failed = await self.finished(
            await self.client.post(self.api, json=fields), "failed", "download"
        )
        self.assertIn("retry", failed["actions"])
        self.assertEqual(failed["total"], fields["size_bytes"])
        self.assertFalse(self.target.exists())
        retry = f"{self.api}/{failed['id']}/retry"
        task = await self.finished(await self.client.post(retry))
        self.assertEqual(task["received"], fields["size_bytes"])
        self.assertEqual(requests, [(paths["weight.bin"], None), (nested, None), (nested, None)])
        self.assertFalse(list(self.models.glob(".studio-download-*")))
        for name, path in paths.items():
            self.assertEqual((self.target / name).read_bytes(), path.encode())

    async def test_anonymous_bundle_bypasses_provider_clients_even_on_hub_hosts(self):
        await self.save_hub_tokens()
        files = {
            "weight.bin": "https://huggingface.co/team/model/resolve/v1/weight.bin",
            "speech/vae.pt": "https://modelscope.cn/models/team/model/resolve/v1/speech/vae.pt",
        }
        requests = []

        def download(url, work, token, progress, *, sha256, direct):
            requests.append((url, token, direct, sha256))
            target = work / "model.part"
            target.write_bytes(b"fixture")
            return target

        digest = hashlib.sha256(b"fixture").hexdigest()
        fields = self.data | {
            "files": files,
            "hashes": dict.fromkeys(files, digest),
            "anonymous": True,
            "size_bytes": len(b"fixture") * len(files),
        }
        with patch("studio_manager.transfers.worker.TransferWorker.run", side_effect=download):
            await self.finished(await self.client.post(self.api, json=fields))
        self.assertCountEqual(requests, [(url, None, True, digest) for url in files.values()])

    async def test_failed_file_set_preserves_existing_files(self):
        source = web.Application()

        async def send_file(request):
            return web.Response(body=b"new weight")

        source.router.add_get("/weight", send_file)
        server = await self.enterAsyncContext(TestServer(source))
        good = str(server.make_url("/weight"))
        self.target.mkdir(parents=True)
        weight = self.target / "weight.bin"
        weight.write_bytes(b"original")
        for files, phase in (
            ({"weight.bin": good}, "install"),
            (
                {"weight.bin": good, "speech/vae.pt": str(server.make_url("/missing"))},
                "download",
            ),
        ):
            await self.finished(
                await self.client.post(self.api, json=self.data | {"files": files}),
                "failed",
                phase,
            )
            self.assertEqual(weight.read_bytes(), b"original")
        for invalid in (
            {"files": {"../escape": good}},
            {"files": {"weight.bin": good}, "url": good},
            {"files": {"weight.bin": good}, "subdirectory": "weights"},
        ):
            self.assertEqual(
                (await self.client.post(self.api, json=self.data | invalid)).status, 400
            )

    async def test_model_packages_skip_repository_metadata_before_extracting_members(
        self,
    ):
        prefix = "official/repo-v2/"
        contents = io.BytesIO(
            packed(
                self.files
                | {
                    prefix + ".git/lfs/objects/copy": b"duplicate weight",
                    prefix + ".gitattributes": b"tracked model",
                }
            )
        )
        with zipfile.ZipFile(contents, "a") as archive:
            link = zipfile.ZipInfo(prefix + "__MACOSX/metadata")
            link.external_attr = stat.S_IFLNK << 16
            archive.writestr(link, "metadata")
        await self.finished(await self.upload(contents.getvalue()))
        self.assertFalse((self.target / ".git").exists())
        self.assertFalse((self.target / "__MACOSX").exists())
        self.assertEqual(
            (self.target / ".gitattributes").read_bytes(), b"tracked model"
        )
        self.assertEqual((self.target / "weight.bin").read_bytes(), b"new weight")

    async def test_generic_archive_preserves_metadata_directories(self):
        self.data["core"] = []
        files = {".git/config": b"metadata", "__MACOSX/example": b"details"}
        await self.finished(await self.upload(packed(files)))
        self.assertEqual(
            {name: (self.target / name).read_bytes() for name in files}, files
        )

    async def test_unpack_an_extensionless_public_tar_as_regular_files(self):
        mount = self.base / "public"
        mount.mkdir()
        original = mount / "abcdef"
        archive = packed(self.files, "tgz")
        original.write_bytes(archive)
        with patch("studio_manager.transfers.archives.AUTODL_DIRECTORY", mount):
            source = self.data | {"public_path": str(original)}
            await self.finished(await self.client.post(self.api, json=source | {"sha256": "0" * 64}), "failed", "extract")
            self.assertFalse(self.target.exists())
            await self.finished(await self.client.post(self.api, json=source | {"sha256": hashlib.sha256(archive).hexdigest()}))
            invalid = await self.client.post(
                self.api, json=self.data | {"public_path": str(self.base / "private")}
            )
            self.assertEqual(invalid.status, 400)
        self.assertFalse((self.target / "weight.bin").is_symlink())
        self.assertEqual(original.read_bytes(), archive)

    async def test_invalid_archives_leave_no_version_or_temporary_files(self):
        pointer = (
            b"version https://git-lfs.github.com/spec/v1\noid sha256:test\nsize 1234\n"
        )
        for contents in (
            b"not a model archive",
            packed({"config.json": b"{}"}),
            packed(self.files | {"official/repo-v2/weight.bin": pointer}),
        ):
            with self.subTest(contents=contents[:10]):
                await self.finished(await self.upload(contents), "failed", "extract")
                self.assertFalse(self.target.exists())

    async def test_select_version_in_multi_version_archive(self):
        contents = self.files | {
            "official/other/weight.bin": b"wrong version",
            "official/other/speech/vae.pt": b"other vae",
        }
        mount = self.base / "public"
        mount.mkdir()
        original = mount / "two-versions"
        original.write_bytes(packed(contents))
        with patch("studio_manager.transfers.archives.AUTODL_DIRECTORY", mount):
            fields = self.data | {"public_path": str(original)}
            ambiguous = await self.client.post(self.api, json=fields)
            await self.finished(ambiguous, "failed", "extract")
            selected = await self.client.post(
                self.api, json=fields | {"subdirectory": "official/repo-v2"}
            )
            await self.finished(selected)
        self.assertEqual((self.target / "weight.bin").read_bytes(), b"new weight")
        self.assertFalse((self.target / "other").exists())

    async def test_conflicting_directory_rolls_back_preceding_file_replacements(self):
        self.target.mkdir(parents=True)
        (self.target / "weight.bin").write_bytes(b"original")
        (self.target / "speech").write_bytes(b"already a file")
        await self.finished(await self.upload(packed(self.files)), "failed")
        self.assertEqual((self.target / "weight.bin").read_bytes(), b"original")
        self.assertEqual((self.target / "speech").read_bytes(), b"already a file")
        self.assertFalse((self.target / "config.json").exists())

    async def test_upload_known_collection_or_standalone_version(self):
        preferred = ["official/repo-v2"]
        collection = self.files | {
            "official/other/weight.bin": b"other",
            "official/other/speech/vae.pt": b"other",
        }
        for fmt in ("zip", "tgz"):
            with self.subTest(fmt=fmt):
                await self.finished(
                    await self.upload(packed(collection, fmt), preferred=preferred)
                )
                self.assertEqual(
                    (self.target / "weight.bin").read_bytes(), b"new weight"
                )
        await self.finished(
            await self.upload(packed(collection), preferred=["unknown"]), "failed", "extract"
        )
        standalone = {
            name.removeprefix("official/repo-v2/"): content
            for name, content in self.files.items()
        }
        await self.finished(await self.upload(packed(standalone), preferred=preferred))

    async def test_destination_must_be_writable_without_traversing_directory_links(
        self,
    ):
        self.target.parent.mkdir(parents=True)
        self.target.symlink_to(self.base, target_is_directory=True)
        response = await self.upload(packed(self.files))
        self.assertEqual(response.status, 403)
        self.assertFalse((self.base / "weight.bin").exists())

    def test_member_names_must_stay_relative(self):
        for name in ("/absolute", "../parent", r"C:\outside"):
            with self.subTest(name=name), self.assertRaises(ValueError):
                relative_path(name)
