"""File and package transfers share destinations with manual library edits."""

import shlex
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from studio_manager.storage.batch_links import batch_links
from studio_manager.storage.library import Library
from studio_manager.storage.public_links import link_public_models
from studio_manager.storage.publisher import FilePublisher
from studio_manager.storage.reservations import ReservationConflict


class ReservationTests(unittest.TestCase):
    def setUp(self):
        self.base = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.models = self.base / "models"
        self.package = self.models / "TTS" / "Voice"
        self.package.mkdir(parents=True)
        self.library = Library(self.models)

    def test_upload_blocks_only_its_destination_and_ancestor_mutations(self):
        lib = self.library
        target = self.package / "new.bin"
        with closing(FilePublisher(lib, "models", "TTS/Voice", "new.bin")) as upload:
            upload.stage().write(b"partial")
            with self.assertRaises(ReservationConflict):
                FilePublisher(lib, "models", "TTS/Voice", "new.bin")
            with self.assertRaises(ReservationConflict):
                self.enterContext(lib.reserve(self.package, tree=True))
            with self.assertRaises(ReservationConflict):
                self.enterContext(lib.reserve(target / "child"))
            with self.assertRaises(ReservationConflict):
                lib.rename("models", "TTS", "moved")
            self.assertFalse(lib.list("models")[0]["writable"])
            with ThreadPoolExecutor(max_workers=1) as pool:
                pool.submit(lib.mkdir, "models", "TTS/Voice", "other").result(timeout=2)
            with lib.reserve(self.package / "sibling.bin"):
                self.assertFalse(target.exists())
        self.assertTrue(lib.list("models")[0]["writable"])
        self.assertEqual(list(self.package.iterdir()), [self.package / "other"])
        with lib.reserve(self.package, tree=True):
            self.assertFalse(target.exists())

    def test_package_protects_file_operations_and_link_entry_points(self):
        lib = self.library
        source = self.models / "source.bin"
        source.write_bytes(b"weights")
        (self.package / "old.bin").write_bytes(b"original")
        link = self.package / "alias.bin"
        with lib.reserve(self.package, tree=True):
            for action in (
                lambda: FilePublisher(lib, "models", "TTS/Voice", "new.bin"),
                lambda: lib.mkdir("models", "TTS/Voice", "new"),
                lambda: lib.rename("models", "TTS/Voice/old.bin", "changed.bin"),
                lambda: lib.move("models", "TTS/Voice/old.bin", "models", ""),
                lambda: lib.move("models", "source.bin", "models", "TTS/Voice"),
                lambda: lib.delete("models", "TTS/Voice/old.bin"),
                lambda: lib.link("models", "source.bin", "models", "TTS/Voice"),
            ):
                with self.assertRaises(ReservationConflict):
                    action()
            commands = shlex.join(["ln", "-s", str(source), str(link)])
            result = batch_links(lib, commands, execute=True)
            self.assertFalse(result["executed"])
            self.assertIn("transfer", result["rows"][0]["message"])
            with (
                patch(
                    "studio_manager.storage.public_links.AUTODL_DIRECTORY", self.models
                ),
                self.assertRaises(ReservationConflict),
            ):
                link_public_models(
                    lib, [{"target": "TTS/Voice/alias.bin", "source": "source.bin"}]
                )
        self.assertFalse(link.is_symlink())
        self.assertEqual((self.package / "old.bin").read_bytes(), b"original")
        lib.rename("models", "TTS/Voice/old.bin", "changed.bin")

    def test_concurrent_installs_can_create_a_shared_parent(self):
        lib = self.library
        parent = self.models / "new"
        with (
            lib.reserve(parent / "A", tree=True) as first,
            lib.reserve(parent / "B", tree=True) as second,
        ):
            with self.assertRaises(ReservationConflict):
                lib.mkdir("models", "", "new")
            lib.mkdir("models", "", "new", reservation=first)
            with self.assertRaises(ReservationConflict):
                lib.mkdir("models", "new", "B", reservation=first)
            lib.mkdir("models", "new", "B", reservation=second)
            lib.mkdir("models", "new", "A", reservation=first)

    def test_publisher_holds_the_download_reservation_through_commit(self):
        lib = self.library
        source = self.base / "source.bin"
        source.write_bytes(b"complete")
        with closing(FilePublisher(lib, "models", "", "copy.bin")) as output:
            output.publish(source)
            with self.assertRaises(ReservationConflict):
                lib.delete("models", "copy.bin")
        self.assertEqual((self.models / "copy.bin").read_bytes(), b"complete")
        lib.delete("models", "copy.bin")
        with self.assertRaises(ReservationConflict):
            output.publish(source)

    def test_upload_preparation_and_publish_failures_release_destinations(self):
        target = self.models / "exists.bin"
        target.touch()
        with self.assertRaises(FileExistsError):
            FilePublisher(self.library, "models", "", target.name)
        self.library.delete("models", target.name)
        with closing(FilePublisher(self.library, "models", "", target.name)) as upload:
            upload.stage().write(b"new")
            target.write_bytes(b"external")
            with self.assertRaises(FileExistsError):
                upload.publish()
        self.assertEqual(target.read_bytes(), b"external")
        self.library.delete("models", target.name)
        self.assertFalse(list(self.models.glob(".studio-upload-*")))

    def test_package_snapshot_checks_only_files_touched_by_the_install(self):
        files = [self.package / name for name in ("a", "b", "c", "d", "e")]
        a, b, c, d, e = files
        for item in (a, b, c, d):
            item.write_bytes(b"original")
        with self.library.reserve(self.package, tree=True) as lease:
            lease.snapshot()
            b.write_bytes(b"external edit")
            c.unlink()
            d.rename(e)
            d.write_bytes(b"original")
            lease.verify(self.package)
            lease.verify(a)
            lease.verify(self.package / "new")
            for changed in (b, c, d, e):
                with self.subTest(changed=changed), self.assertRaises(FileExistsError):
                    lease.verify(changed)
