import json
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from studio_manager.storage import library as library_module
from studio_manager.storage.catalog import ModelCatalog
from studio_manager.storage.library import Library
from studio_manager.storage.weights import is_model_weight


class LibraryTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()
        self.models = self.base / "models"
        self.shared = self.base / "public"
        self.models.mkdir()
        self.shared.mkdir()
        self.library = Library(self.models, [("Public library", self.shared)])
        self.public_id = self.library.roots()[1]["id"]

    def test_archive_weight_check_validates_each_indexed_shard(self):
        folder = self.models / "shards"
        first, second = "part-1.safetensors", "part-2.safetensors"
        folder.mkdir()
        (folder / first).write_bytes(b"weights")
        index = folder / "model.safetensors.index.json"
        index.write_text(json.dumps({"weight_map": {"a": first, "b": second}}))
        self.assertFalse(is_model_weight(index))
        (folder / second).write_bytes(b"weights")
        self.assertTrue(is_model_weight(index))
        index.write_text(json.dumps({"weight_map": {"a": "../" + second}}))
        self.assertFalse(is_model_weight(index))

    def test_root_inventory_from_comfy(self):
        extra = self.base / "more"
        extra.mkdir()
        private = self.base / "custom_nodes"
        private.mkdir()
        (self.models / "loras").mkdir()
        folders = SimpleNamespace(
            models_dir=self.models,
            folder_names_and_paths={
                "loras": ([str(self.models / "loras"), str(extra)], {".safetensors"}),
                "custom_nodes": ([str(private)], set()),
            },
        )
        with (
            patch.object(library_module, "AUTODL_DIRECTORY", self.shared),
            patch.dict(os.environ, STUDIO_MANAGER_SOURCE_DIRS=str(self.shared)),
        ):
            library = Library.from_comfy(folders)
            roots = library.roots()
        self.assertEqual(
            [r["path"] for r in roots],
            list(map(str, (self.models, self.shared, extra))),
        )
        self.assertEqual([r["writable"] for r in roots], [True, False, True])
        self.assertEqual(roots[0]["label"], "Default location")
        self.assertEqual(roots[1]["id"], self.public_id)
        second = roots[2]["id"]
        library.mkdir(second, "", "new-é-folder")
        (extra / "extra.bin").touch()
        library.rename(second, "extra.bin", "model.bin")
        library.move(second, "model.bin", "models", "loras")
        self.assertTrue((self.models / "loras" / "model.bin").is_file())
        with patch("os.access", return_value=False):
            self.assertFalse(library.is_writable(second))
            with self.assertRaises(PermissionError):
                library.mkdir(second, "", "another")

    def test_group_external_storage_without_exposing_unregistered_siblings(self):
        external = self.base / "Shared" / "models"
        for name in ("checkpoints", "vae", "clip", "text_encoders", "private"):
            (external / name).mkdir(parents=True)
        (self.models / "checkpoints").mkdir()
        (self.models / "checkpoints" / "mine.pt").touch()
        folders = SimpleNamespace(
            models_dir=self.models,
            folder_names_and_paths={
                "checkpoints": (
                    [external / "checkpoints", self.models / "checkpoints"],
                    {".pt"},
                ),
                "vae": ([external / "vae"], {".pt"}),
                "text_encoders": (
                    [external / "clip", external / "text_encoders"],
                    {".pt"},
                ),
            },
        )
        library = Library.from_comfy(folders)
        roots = library.roots()
        self.assertEqual(roots[0]["kind"], "local")
        self.assertNotIn("group", roots[0])
        self.assertEqual(
            [r["label"] for r in roots[1:]],
            ["checkpoints", "vae", "clip", "text_encoders"],
        )
        for root in roots[1:]:
            self.assertEqual(root["kind"], "registered")
            self.assertEqual(root["group"], {"label": "Shared", "path": str(external)})
        self.assertEqual(library.list(roots[1]["id"]), [])
        self.assertEqual(library.list("models", "checkpoints")[0]["name"], "mine.pt")
        for root_id, path in [(str(external), ""), (roots[1]["id"], "../private")]:
            with self.assertRaises(ValueError):
                library.list(root_id, path)
        catalog = ModelCatalog(library, folders)
        self.assertEqual(
            [item["root"] for item in catalog.categories["checkpoints"]],
            [roots[1]["id"], "models"],
        )

    def test_public_mount_can_supply_link_targets_without_a_browser_entry(self):
        folders = SimpleNamespace(models_dir=self.models, folder_names_and_paths={})
        with (
            patch.object(library_module, "AUTODL_DIRECTORY", self.shared),
            patch.dict(os.environ, STUDIO_MANAGER_SOURCE_DIRS=""),
        ):
            library = Library.from_comfy(folders)
        self.assertEqual([r["id"] for r in library.roots()], ["models"])
        source = self.shared / "weight.bin"
        source.touch()
        (self.models / "alias.bin").symlink_to(source)
        self.assertTrue(library.list("models")[0]["linkable"])

    def test_auto_registered_transfer_folders_are_never_model_locations(self):
        scratch = self.base / ".studio-download-abc"
        (scratch / "snapshots").mkdir(parents=True)
        alias = self.base / "aliased"
        alias.symlink_to(scratch / "snapshots", target_is_directory=True)
        temporary = self.models / ".studio-upload-def"
        temporary.mkdir()
        (self.models / "vae").mkdir()
        folders = SimpleNamespace(
            models_dir=self.models,
            folder_names_and_paths={
                "vae": (
                    [self.models / "vae", scratch, scratch / "snapshots", alias],
                    {".pt"},
                ),
                ".studio-download-abc": ([self.models / "vae"], set()),
                "temporary": ([temporary], set()),
            },
        )
        library = Library.from_comfy(folders)
        self.assertEqual([root["id"] for root in library.roots()], ["models"])
        catalog = ModelCatalog(library, folders)
        self.assertEqual(list(catalog.categories), ["vae"])
        self.assertEqual([loc["path"] for loc in catalog.categories["vae"]], ["vae"])

    def test_nested_public_source_protected_through_all_registered_roots(self):
        disk = self.base / "disk"
        public = disk / "models" / "public"
        nested = public / "checkpoints"
        nested.mkdir(parents=True)
        (nested / "shared.bin").touch()
        alias = self.base / "registered-alias"
        alias.symlink_to(public, target_is_directory=True)
        folders = SimpleNamespace(
            models_dir=self.models,
            folder_names_and_paths={
                "weights": ([disk, alias, nested], {".bin"}),
            },
        )
        with patch.dict(os.environ, STUDIO_MANAGER_SOURCE_DIRS=str(public)):
            library = Library.from_comfy(folders)
        locations = {r["path"]: r for r in library.roots()}
        disk_id = locations[str(disk)]["id"]
        nested_id = locations[str(nested)]["id"]
        self.assertTrue(locations[str(disk)]["writable"])
        self.assertFalse(locations[str(public)]["writable"])
        self.assertFalse(locations[str(nested)]["writable"])
        self.assertFalse(library.is_writable(disk_id, "models/public/checkpoints"))
        self.assertFalse(library.list(disk_id, "")[0]["writable"])
        self.assertFalse(library.list(disk_id, "models")[0]["writable"])
        self.assertFalse(
            library.list(disk_id, "models/public/checkpoints")[0]["writable"]
        )
        self.assertTrue(library.is_writable(disk_id, "models"))
        library.mkdir(disk_id, "models", "mine")
        self.assertTrue(library.list(disk_id, "models")[0]["writable"])
        for path in [
            "models",
            "models/public",
            "models/public/checkpoints",
            "models/public/checkpoints/shared.bin",
        ]:
            with self.subTest(path=path), self.assertRaises(PermissionError):
                library.rename(disk_id, path, "renamed")
        with self.assertRaises(PermissionError):
            library.move(disk_id, "models", "models", "")
        with self.assertRaises(PermissionError):
            library.delete(disk_id, "models/public/checkpoints/shared.bin")
        with self.assertRaises(PermissionError):
            library.mkdir(nested_id, "", "new")
        library.link(nested_id, "shared.bin", disk_id, "models/mine")
        self.assertTrue(
            (disk / "models" / "mine" / "shared.bin").samefile(nested / "shared.bin")
        )

    def test_file_operations_and_collisions(self):
        self.library.mkdir("models", "", "weights")
        (self.models / "one.bin").write_bytes(b"123")
        (self.models / "taken.bin").write_bytes(b"keep")
        with self.assertRaises(FileExistsError):
            self.library.rename("models", "one.bin", "taken.bin")
        self.assertEqual((self.models / "taken.bin").read_bytes(), b"keep")
        self.library.rename("models", "one.bin", "new-é.bin")
        self.library.move("models", "new-é.bin", "models", "weights")
        (entry,) = self.library.list("models", "weights")
        self.assertEqual(
            (entry["kind"], entry["path"], entry["size"]), ("file", "weights/new-é.bin", 3)
        )
        with self.assertRaises(OSError):
            self.library.delete("models", "weights")
        with self.assertRaises(ValueError):
            self.library.move("models", "weights", "models", "weights")
        self.library.delete("models", "weights/new-é.bin")
        self.library.delete("models", "weights")
        self.assertFalse((self.models / "weights").exists())

    def test_link_shared_file_and_remove_broken_link(self):
        target = self.shared / "model.bin"
        target.write_bytes(b"weights")
        (self.shared / "alias.bin").symlink_to("model.bin")
        self.library.link(self.public_id, "alias.bin", "models", "", "link-é.bin")
        (entry,) = self.library.list("models", "")
        self.assertTrue(entry["linkable"])
        self.assertTrue(entry["is_file"])
        self.assertEqual(
            (entry["kind"], entry["size"], entry["broken"]), ("link", 7, False)
        )
        self.assertEqual((self.models / "link-é.bin").read_bytes(), b"weights")
        self.library.delete("models", "link-é.bin")
        self.assertEqual(target.read_bytes(), b"weights")
        self.library.link(self.public_id, "model.bin", "models", "")
        target.unlink()
        (entry,) = self.library.list("models", "")
        self.assertTrue(entry["broken"])
        self.assertFalse(entry["linkable"])
        self.assertFalse(entry["is_file"])
        with self.assertRaises(FileExistsError):
            self.library.mkdir("models", "", "model.bin")
        self.library.delete("models", "model.bin")
        self.assertEqual(self.library.list("models"), [])

    def test_move_relative_link_keeps_original_target(self):
        target = self.shared / "model.bin"
        target.touch()
        (self.models / "alias.bin").symlink_to("../public/model.bin")
        self.library.mkdir("models", "", "folder")
        self.library.move("models", "alias.bin", "models", "folder")
        moved = self.models / "folder" / "alias.bin"
        self.assertTrue(moved.is_symlink())
        self.assertTrue(moved.samefile(target))

    def test_invalid_paths_and_read_only_sources(self):
        (self.models / "outside").symlink_to(self.shared, target_is_directory=True)
        (self.shared / "weight").touch()
        with self.assertRaises(PermissionError):
            self.library.mkdir("models", "outside", "new")
        with self.assertRaises(PermissionError):
            self.library.move(self.public_id, "weight", "models", "")
        with self.assertRaises(PermissionError):
            self.library.link(self.public_id, "weight", self.public_id, "", "new")
        outside_file = self.base / "outside.bin"
        outside_file.touch()
        (self.models / "outside.bin").symlink_to(outside_file)
        with self.assertRaises(PermissionError):
            self.library.link("models", "outside.bin", "models", "", "new")
        for name in ["", ".", "..", "../outside", "/tmp/file", "x\\y", "C:x", "a\x00b"]:
            with self.subTest(name=name), self.assertRaises(ValueError):
                self.library.mkdir("models", "", name)
        for path in ["", "/file", "../outside", "other/../file", "C:\\folder\\file"]:
            with self.subTest(path=path), self.assertRaises(ValueError):
                self.library.delete("models", path)
        self.library.delete("models", "outside")
        self.assertTrue((self.shared / "weight").is_file())

    def test_transfer_staging_files_are_reserved(self):
        for name in [".studio-download-123", ".studio-upload-123"]:
            (self.models / name).touch()
            with self.assertRaises(ValueError):
                self.library.delete("models", name)
            with self.assertRaises(ValueError):
                self.library.rename("models", name, "mine")
        self.assertEqual(self.library.list("models"), [])
