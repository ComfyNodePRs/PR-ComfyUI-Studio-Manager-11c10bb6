import asyncio
import json
import os
import runpy
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import patch

from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer
from studio_manager.routes import register_routes
from studio_manager.speech.layout import PACKAGES


class RouteTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        workspace = self.enterContext(tempfile.TemporaryDirectory())
        self.base = Path(workspace).resolve()
        self.models = self.base / "models"
        (self.models / "loras").mkdir(parents=True)
        self.paths = types.SimpleNamespace(
            __file__=str(self.base / "folder_paths.py"),
            models_dir=self.models,
            get_directory_by_type=lambda area: self.base / area,
            folder_names_and_paths={"loras": ([str(self.models / "loras")], {".pt"})},
            get_input_directory=lambda: str(self.base / "input"),
            get_system_user_directory=lambda name: self.base / ("__" + name),
        )
        routes = web.RouteTableDef()
        register_routes(routes, self.paths)
        app = web.Application()
        app.add_routes(routes)
        self.client = await self.enterAsyncContext(TestClient(TestServer(app)))

    def model_files(self, directory, *names):
        directory.mkdir(parents=True, exist_ok=True)
        for name in names:
            (directory / name).parent.mkdir(parents=True, exist_ok=True)
            (directory / name).write_bytes(b"{}")
        for name in names:
            if name.endswith(".safetensors.index.json"):
                index = directory / name
                shards = sorted(index.parent.glob("*.safetensors"))
                weights = {f"layer.{i}": path.name for i, path in enumerate(shards)}
                index.write_text(json.dumps({"weight_map": weights}), encoding="utf-8")
        return directory

    async def voice_models(self):
        response = await self.client.get("/studio-manager/voice-models")
        self.assertEqual(response.status, 200)
        return (await response.json())["directories"]

    async def test_media_folders_are_isolated_and_never_overwrite(self):
        folder = self.base / "input" / "shots"
        folder.mkdir(parents=True)
        (self.base / "output").mkdir()
        (self.base / "output" / "result.png").write_bytes(b"image")
        (folder / ".hidden").write_text("hidden")
        url = "/studio-manager/media/input/"
        root = (await (await self.client.get(url + "root")).json())["root"]
        args = {"root": root, "path": "shots", "name": "clip.mp4"}
        for status in (200, 409):
            response = await self.client.post(url + "upload", params=args, data=b"video")
            self.assertEqual(response.status, status)
        listing = await self.client.get(url + "list", params={"root": root})
        entries = (await listing.json())["entries"]
        self.assertEqual([e["path"] for e in entries], ["", "shots"])
        for filters, expected in [
            ({"folder": "shots"}, ["shots", "shots/clip.mp4"]),
            ({"folder": "shots", "folders_only": "true"}, ["shots"]),
            ({"q": "ClIp"}, ["", "shots/clip.mp4"]),
        ]:
            listing = await self.client.get(url + "list", params={"root": root, **filters})
            self.assertEqual([e["path"] for e in (await listing.json())["entries"]], expected)
        invalid = await self.client.get(url + "list", params={"root": root, "folder": "../output"})
        self.assertEqual(invalid.status, 400)
        args.update(path="shots/clip.mp4", name="new.mp4")
        response = await self.client.get(url + "file", params=args, headers={"Range": "bytes=1-3"})
        self.assertEqual(response.status, 206)
        self.assertEqual(await response.read(), b"ide")
        self.assertEqual((await self.client.post(url + "rename", json=args)).status, 200)
        args["path"] = "shots/new.mp4"
        self.assertEqual((await self.client.post(url + "delete", json=args)).status, 200)
        self.assertFalse((folder / "new.mp4").exists())
        rejected = {
            "../output/result.png": 400,
            "/shots/.hidden": 400,
            "shots/.hidden": 400,
            "shots": 403,
        }
        if os.name != "nt":
            (folder / "link").symlink_to(self.base / "output", target_is_directory=True)
            (folder / "linked.png").symlink_to(self.base / "output/result.png")
            rejected.update({"shots/link/result.png": 403, "shots/linked.png": 403})
        for path, status in rejected.items():
            with self.subTest(path=path):
                args["path"] = path
                read = await self.client.get(url + "file", params=args)
                delete = await self.client.post(url + "delete", json=args)
                self.assertEqual(read.status, status)
                self.assertEqual(delete.status, status)
        self.assertEqual((self.base / "output/result.png").read_bytes(), b"image")
        args["path"] = "result.png"
        result = await self.client.post("/studio-manager/media/output/delete", json=args)
        self.assertEqual(result.status, 400)

    async def test_instance_only_reports_running_manager_policy(self):
        self.paths.base_path = str(self.base / "data")
        policy = {"network_mode": "public", "security_level": "strong"}
        core = types.SimpleNamespace(get_config=lambda: {**policy, "other": "private"})
        with patch.dict(sys.modules, {"comfyui_manager.glob.manager_core": core}):
            response = await self.client.get("/studio-manager/instance")
            self.assertEqual(response.status, 200)
            info = await response.json()
            self.assertEqual(info["manager"], policy)
            self.assertEqual(info["directory"], str(self.base))

    async def test_instance_skips_inaccessible_scene_directories(self):
        for checks, expected in [
            ([False, PermissionError()], "standard"),
            ([PermissionError(), True], "autodl-container"),
        ]:
            with self.subTest(scene=expected), patch("studio_manager.routes.instance.Path") as path:
                path.return_value.is_dir.side_effect = checks
                response = await self.client.get("/studio-manager/instance")
                self.assertEqual(response.status, 200)
                self.assertEqual((await response.json())["scene"], expected)

    async def test_instance_scene_uses_directories_with_app_priority(self):
        app = self.base / ".autodl/MiniMax"
        container = self.base / "root/autodl-tmp"

        async def scene():
            with patch("studio_manager.routes.instance.Path", lambda path: self.base / path.lstrip("/")):
                response = await self.client.get("/studio-manager/instance")
                self.assertEqual(response.status, 200)
                return (await response.json())["scene"]

        self.assertEqual(await scene(), "standard")
        container.mkdir(parents=True)
        app.parent.mkdir()
        app.touch()
        self.assertEqual(await scene(), "autodl-container")
        app.unlink()
        app.mkdir()
        self.assertEqual(await scene(), "autodl-app")
        container.rmdir()
        self.assertEqual(await scene(), "autodl-app")

    async def test_latest_connected_client(self):
        sockets = {}
        server = types.SimpleNamespace(PromptServer=types.SimpleNamespace(
            instance=types.SimpleNamespace(sockets=sockets)
        ))

        async def latest():
            response = await self.client.get("/studio-manager/active-client")
            self.assertEqual(response.status, 200)
            return (await response.json())["client_id"]

        with patch.dict(sys.modules, {"server": server}):
            self.assertIsNone(await latest())
            sockets["first"] = types.SimpleNamespace(closed=False)
            sockets["second"] = types.SimpleNamespace(closed=False)
            self.assertEqual(await latest(), "second")
            sockets["second"].closed = True
            self.assertEqual(await latest(), "first")
            del sockets["first"]
            self.assertIsNone(await latest())

    async def test_prestartup_and_completion_use_the_same_registered_folders(self):
        root = self.base / "shared" / "TTS"
        root.mkdir(parents=True)
        self.paths.folder_names_and_paths["TTS"] = ([str(root)], set())

        def register(key, path):
            paths = self.paths.folder_names_and_paths.setdefault(key, ([], set()))[0]
            if path not in paths:
                paths.append(path)

        self.paths.add_model_folder_path = register
        with patch.dict(sys.modules, {"folder_paths": self.paths}):
            runpy.run_path(
                str(Path(__file__).resolve().parents[1] / "prestartup_script.py")
            )
        self.assertTrue((self.models / "TTS").is_dir())
        categories = (
            await (await self.client.get("/studio-manager/categories")).json()
        )["categories"]
        self.assertEqual(
            [p["absolute"] for p in categories["TTS"]],
            [str(root), str(self.models / "TTS")],
        )
        key = "qwen3_tts/Qwen3-TTS-12Hz-1.7B-CustomVoice"
        directory = self.model_files(self.models / "TTS" / key, "config.json")
        package = await self.package(key)
        self.assertFalse(package["ready"])
        self.assertEqual(package["location"], str(directory))
        self.assertEqual(package["storage"], {"root": "models", "path": "TTS/" + key})
        key = "qwen3_tts/Qwen3-TTS-12Hz-1.7B-Base"
        new = await self.package(key)
        self.assertFalse(new["ready"])
        self.assertEqual(new["location"], str(root / key))
        self.assertEqual(new["storage"], {"root": categories["TTS"][0]["root"], "path": key})

    async def package(self, key):
        response = await self.client.get("/studio-manager/voice-package", params={"directory": key})
        self.assertEqual(response.status, 200)
        return await response.json()

    async def test_all_voice_packages_require_their_configuration_and_weights(self):
        root = self.models / "TTS"
        expected = {}
        for key, spec in PACKAGES.items():
            files = [group[0] for group in spec["required_files"]]
            folder = self.model_files(root / key, *files[:-1])
            self.assertFalse((await self.package(key))["ready"], key)
            self.model_files(folder, files[-1])
            self.assertTrue((await self.package(key))["ready"], key)
            expected[key] = str(folder)
        self.assertEqual(await self.voice_models(), expected)

    async def test_complete_shared_models_take_priority_over_partial_installs(self):
        key = "qwen3_tts/Qwen3-TTS-12Hz-1.7B-CustomVoice"
        shared = self.base / "shared" / "TTS"
        self.paths.folder_names_and_paths["TTS"] = ([str(shared)], set())
        files = [group[0] for group in PACKAGES[key]["required_files"]]
        local = self.model_files(self.models / "TTS" / key, *files)
        self.assertEqual((await self.voice_models())[key], str(local))
        self.model_files(shared / key, "config.json")
        self.assertEqual((await self.package(key))["location"], str(local))
        self.model_files(shared / key, *files)
        self.assertEqual((await self.voice_models())[key], str(shared / key))
        self.assertEqual((await self.package(key))["storage"]["path"], key)

    async def test_progress_only_reports_the_requested_running_step(self):
        registry = types.SimpleNamespace(
            prompt_id="current",
            nodes={
                "a": {"state": "finished", "value": 10, "max": 10},
                "b": {"state": "running", "value": 0, "max": 1},
            },
        )
        progress = types.SimpleNamespace(
            get_progress_state=lambda: registry,
            NodeState=types.SimpleNamespace(Running="running"),
        )
        with patch.dict(sys.modules, {"comfy_execution.progress": progress}):
            address = "/studio-manager/progress/"
            self.assertEqual(
                await (await self.client.get(address + "current")).json(), {}
            )
            registry.nodes["b"].update(value=3, max=8)
            self.assertEqual(
                await (await self.client.get(address + "other")).json(), {}
            )
            self.assertEqual(
                await (await self.client.get(address + "current")).json(),
                {"value": 3, "max": 8},
            )

    async def test_changed_tokens_are_private_and_survive_a_new_request(self):
        address = "/studio-manager/settings"
        saved = await self.client.post(address, json={"modelscope": "test-key"})
        self.assertEqual(await saved.json(), {"huggingface": False, "modelscope": True})
        invalid = await self.client.post(
            address, json={"modelscope": "", "huggingface": 1}
        )
        self.assertEqual(invalid.status, 400)
        self.assertEqual(
            await (await self.client.get(address)).json(), await saved.json()
        )
        config = self.base / "__studio_manager/tokens.json"
        if os.name == "posix":
            self.assertEqual(config.stat().st_mode & 0o777, 0o600)
        await self.client.post(address, json={"huggingface": "second-test-key"})
        cleared = await self.client.post(address, json={"modelscope": ""})
        self.assertEqual(
            await cleared.json(), {"huggingface": True, "modelscope": False}
        )

    async def test_upload_collision_and_catalog_of_nested_link(self):
        url = "/studio-manager/transfers"
        params = {"kind": "upload", "root": "models", "path": "loras", "name": "snow-é #1.pt"}
        uploaded = await self.client.post(url, params=params, data=b"first")
        self.assertEqual(uploaded.status, 200)
        self.assertEqual(
            (await self.client.post(url, params=params, data=b"other")).status, 409
        )
        self.assertEqual((self.models / "loras/snow-é #1.pt").read_bytes(), b"first")
        (self.models / "loras/sub").mkdir()
        link = await self.client.post(
            "/studio-manager/files/link",
            json={
                "root": "models",
                "path": "loras/snow-é #1.pt",
                "dest_root": "models",
                "dest_path": "loras/sub",
                "name": "alias.pt",
            },
        )
        self.assertEqual(link.status, 200)
        response = await self.client.get("/studio-manager/catalog/loras")
        entries = {item["path"]: item for item in (await response.json())["entries"]}
        self.assertEqual(entries["sub/alias.pt"]["size"], 5)
        self.assertTrue(entries["sub"]["directory"])
        self.assertEqual(entries["sub/alias.pt"]["link_state"], "linked")
        for filters, expected in [
            ({"folder": ""}, ["sub", "snow-é #1.pt"]),
            ({"folder": "", "folders_only": "true"}, ["sub"]),
            ({"folder": "sub"}, ["sub", "sub/alias.pt"]),
            ({"q": "LoRaS/Sub"}, ["sub/alias.pt"]),
        ]:
            listing = await self.client.get("/studio-manager/catalog/loras", params=filters)
            self.assertEqual([e["path"] for e in (await listing.json())["entries"]], expected)
        invalid = await self.client.get("/studio-manager/catalog/loras?folder=..")
        self.assertEqual(invalid.status, 400)

        alias = {"root": "models", "path": "loras/sub/alias.pt"}
        renamed = await self.client.post(
            "/studio-manager/files/rename", json=alias | {"name": "new.pt"}
        )
        self.assertEqual(renamed.status, 200)
        source = self.models / "loras/snow-é #1.pt"
        new_link = self.models / "loras/sub/new.pt"
        self.assertTrue(new_link.is_symlink() and new_link.samefile(source))
        self.assertEqual(source.read_bytes(), b"first")
        source.rename(source.with_name("moved.pt"))
        response = await self.client.get("/studio-manager/catalog/loras")
        entries = {item["path"]: item for item in (await response.json())["entries"]}
        self.assertEqual(entries["sub/new.pt"]["link_state"], "broken")
        deleted = await self.client.post(
            "/studio-manager/files/delete",
            json={"root": "models", "path": "loras/sub/new.pt"},
        )
        self.assertEqual(deleted.status, 200)
        self.assertFalse(os.path.lexists(new_link))
        self.assertEqual(source.with_name("moved.pt").read_bytes(), b"first")

    async def test_stop_and_delete_a_running_download(self):
        started, release = asyncio.Event(), asyncio.Event()

        async def slow_file(request):
            stream = web.StreamResponse(
                headers={"Content-Length": "1048576", "ETag": '"v1"'}
            )
            await stream.prepare(request)
            await stream.write(b"x" * 131072)
            started.set()
            await release.wait()
            return stream

        origin = web.Application()
        origin.router.add_get("/model.bin", slow_file)
        server = await self.enterAsyncContext(TestServer(origin))
        api = "/studio-manager/transfers"
        try:
            response = await self.client.post(
                api,
                json={
                    "root": "models",
                    "path": "loras",
                    "kind": "download",
                    "url": str(server.make_url("/model.bin")),
                },
            )
            task = (await response.json())["task"]
            item = api + "/" + task["id"]
            await asyncio.wait_for(started.wait(), timeout=8)
            stopped = await asyncio.wait_for(
                self.client.post(item + "/stop"), timeout=5
            )
            self.assertEqual((await stopped.json())["task"]["status"], "stopped")
            started.clear()
            resume = await self.client.post(item + "/retry")
            self.assertEqual(resume.status, 200)
            await asyncio.wait_for(started.wait(), timeout=8)
            deleted = await asyncio.wait_for(
                self.client.post(item + "/discard"), timeout=5
            )
            self.assertEqual(deleted.status, 200)
            self.assertEqual((await (await self.client.get(api)).json())["tasks"], [])
            self.assertFalse((self.models / "loras/model.bin").exists())
            self.assertEqual(list(self.models.glob(".studio-download-*")), [])
        finally:
            release.set()

    async def test_batch_symlinks_require_preview_and_execution_to_be_distinct_operations(
        self,
    ):
        source = self.models / "original-é.bin"
        source.write_bytes(b"model")
        target = self.models / "loras/my-model-é.bin"
        commands = {"commands": f'ln -s "{source}" "{target}"'}
        url = "/studio-manager/symlinks/"
        preview = await self.client.post(url + "preview", json=commands)
        self.assertEqual(preview.status, 200)
        data = await preview.json()
        self.assertFalse(data["executed"])
        self.assertEqual(data["rows"][0]["status"], "ready")
        self.assertFalse(os.path.lexists(target))
        for status in ("created", "exists"):
            response = await self.client.post(url + "execute", json=commands)
            self.assertEqual(response.status, 200)
            self.assertEqual((await response.json())["rows"][0]["status"], status)
            self.assertTrue(target.is_symlink() and target.samefile(source))
