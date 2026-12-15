import os
import shlex
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from studio_manager.storage import batch_links as links
from studio_manager.storage.library import Library


def command(source, target):
    return shlex.join(["ln", "-s", str(source), str(target)])


class BatchLinkTests(unittest.TestCase):
    def setUp(self):
        self.base = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.models = self.base / "models"
        self.public = self.base / "public"
        self.disk = self.base / "storage"
        self.data = self.base / "mounts" / "data"
        self.shared = self.disk / "shared"
        self.models.mkdir()
        self.shared.mkdir(parents=True)
        self.public.mkdir()
        self.data.parent.mkdir()
        self.data.symlink_to(self.disk, target_is_directory=True)
        self.enterContext(patch.object(links, "AUTODL_DIRECTORY", self.public))
        self.enterContext(patch.object(links, "AUTODL_DATA_DIRECTORY", self.data))
        self.library = Library(self.models, [("Shared Source", self.shared)])
        self.source = self.public / "weights" / "example"
        self.source.parent.mkdir(parents=True)
        self.source.write_bytes(b"weight")
        self.target = self.data / "model.safetensors"

    def batch(self, commands, execute=False):
        return links.batch_links(self.library, commands, execute=execute)

    def test_preview_create_and_repeat_with_mount_alias_and_quotes(self):
        other = self.shared / "model-é 2 #.bin"
        other.write_bytes(b"extra")
        dest = self.models / "copy-é 2 #.bin"
        commands = "\r\n".join(
            [
                "# Prepare models",
                command(self.source, self.target),
                "",
                command(other, dest).replace("ln -s ", "ln -s -- ", 1),
            ]
        )
        preview = self.batch(commands)
        self.assertFalse(preview["executed"])
        self.assertEqual([r["line"] for r in preview["rows"]], [2, 4])
        self.assertEqual([r["status"] for r in preview["rows"]], ["ready", "ready"])
        self.assertEqual(preview["rows"][0]["target"], str(self.target))
        self.assertFalse(self.target.is_symlink())
        self.assertFalse(dest.is_symlink())

        result = self.batch(commands, True)
        self.assertTrue(result["executed"])
        self.assertEqual([r["status"] for r in result["rows"]], ["created", "created"])
        self.assertTrue(self.target.is_symlink())
        self.assertTrue(self.target.samefile(self.source))
        self.assertEqual(dest.read_bytes(), b"extra")
        self.assertEqual(
            [r["status"] for r in self.batch(commands, True)["rows"]],
            ["exists", "exists"],
        )

    def test_invalid_lines_prevent_every_write(self):
        valid = command(self.source, self.target)
        commands = "\n".join(
            [
                valid,
                valid + "; echo done",
                valid.replace("ln -s ", "ln -sf "),
                "ln -s relative " + str(self.target),
                'ln -s "' + str(self.source) + '"',
                valid + " | cat",
                valid.replace(self.source.name, "$(name)"),
            ]
        )
        result = self.batch(commands, True)
        self.assertFalse(result["executed"])
        self.assertEqual(result["rows"][0]["status"], "ready")
        self.assertTrue(
            all(r["status"] == "invalid" and r["message"] for r in result["rows"][1:])
        )
        self.assertFalse(self.target.is_symlink())
        for text in ("", " # Empty\n", None, "\n".join([valid] * 257)):
            with self.subTest(text=str(text)[:20]), self.assertRaises(ValueError):
                self.batch(text, True)

    def test_invalid_locations_collisions_and_data_disk_scope(self):
        outside = self.base / "outside"
        outside.mkdir()
        (outside / "private").touch()
        (self.models / "unsafe-source").symlink_to(outside / "private")
        (self.models / "other-dir").symlink_to(outside, target_is_directory=True)
        (self.data / "ComfyUI" / "custom_nodes").mkdir(parents=True)
        (self.data / "env" / "site-packages").mkdir(parents=True)
        (self.data / "folder").mkdir()
        existing = self.models / "existing"
        existing.write_bytes(b"original")
        dangling = self.models / "dangling"
        dangling.symlink_to(self.models / "missing")
        for source, target in (
            (self.source, outside / "file.bin"),
            (self.source, self.models / "other-dir" / "file.bin"),
            (outside / "private", self.target),
            (self.models / "unsafe-source", self.target),
            (self.source, self.public / "other.bin"),
            (self.source, self.shared / "other.bin"),
            (self.source, self.data / "shared" / "other.bin"),
            (self.source, self.data / "bad.py"),
            (self.source, self.data / "ComfyUI" / "custom_nodes" / "foo.bin"),
            (self.source, self.data / "env" / "site-packages" / "startup.pth"),
            (self.source, self.models / ".studio-download-hidden.bin"),
            (self.source, self.models / ".." / "bad.bin"),
            (self.source, self.models / "missing" / "model.bin"),
            (self.public / "missing.bin", self.target),
            (self.source, existing),
            (self.source, dangling),
            (self.source, self.data / "folder"),
        ):
            with self.subTest(source=source, target=target):
                result = self.batch(command(source, target), True)
                self.assertFalse(result["executed"])
                self.assertEqual(result["rows"][0]["status"], "invalid")
        self.assertEqual(existing.read_bytes(), b"original")
        self.assertEqual(os.readlink(dangling), str(self.models / "missing"))

    def test_duplicate_destination_and_concurrent_retry(self):
        other = self.models / "a.pt"
        other.touch()
        result = self.batch(
            "\n".join([command(self.source, self.target), command(other, self.target)]),
            True,
        )
        self.assertFalse(result["executed"])
        self.assertFalse(self.target.is_symlink())
        with ThreadPoolExecutor(max_workers=4) as pool:
            results = list(
                pool.map(
                    lambda _: self.batch(command(self.source, self.target), True),
                    range(4),
                )
            )
        statuses = [result["rows"][0]["status"] for result in results]
        self.assertCountEqual(statuses, ["created", "exists", "exists", "exists"])

    def test_rechecks_parent_and_reports_partial_result(self):
        vulnerable = self.models / "sub"
        vulnerable.mkdir()
        other = self.base / "other"
        other.mkdir()
        create = links._create

        def race(source, target):
            if target.parent == vulnerable:
                vulnerable.rename(self.models / "moved")
                vulnerable.symlink_to(other, target_is_directory=True)
            return create(source, target)

        cmds = "\n".join(
            [
                command(self.source, self.target),
                command(self.source, vulnerable / "other.bin"),
            ]
        )
        with patch.object(links, "_create", race):
            result = self.batch(cmds, True)
        self.assertTrue(result["executed"])
        self.assertEqual([r["status"] for r in result["rows"]], ["created", "failed"])
        self.assertTrue(self.target.samefile(self.source))
        self.assertFalse(os.path.lexists(other / "other.bin"))
