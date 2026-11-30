"""Offline regression tests for download history and filename cleanup."""

from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
import unittest
from unittest.mock import patch

import engine
from rename import apply_renames, preview_renames


FIRST = "QaGood00001"
SECOND = "QaGood00002"


def save_audio(url, directory, emit, stop):
    identifier = engine.video_id(url)
    (directory / f"Track [{identifier}].mp3").write_bytes(identifier.encode())


class LibraryTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.folder = self.root / "Music"
        self.folder.mkdir()
        self.playlist = self.root / "playlist.txt"

    def download(self, links, downloader=save_audio, folder=None):
        self.playlist.write_text("\n".join(links), encoding="utf-8")
        outcomes = []

        def collect(kind, message):
            if kind in {"saved", "skipped", "error"}:
                outcomes.append(kind)

        with (
            patch.object(engine, "_download", side_effect=downloader),
            patch.object(engine, "_fallback_title", return_value=""),
            patch.object(engine.importlib.util, "find_spec", return_value=True),
            patch.object(engine.shutil, "which", return_value="/usr/bin/tool"),
        ):
            engine.run_batch(self.playlist, folder or self.folder, collect, Event())
        return outcomes

    def test_history_survives_manual_rename_move_and_delete(self):
        watch = f"https://www.youtube.com/watch?v={FIRST}"
        short = f"https://youtu.be/{FIRST}?t=20"
        self.assertEqual(self.download([short, watch]), ["saved", "skipped"])
        original = self.folder / f"Track [{FIRST}].mp3"
        renamed = original.rename(self.folder / "My own title.mp3")
        self.assertEqual(self.download([watch]), ["skipped"])
        moved = renamed.rename(self.root / "My own title.mp3")
        self.assertEqual(self.download([watch]), ["skipped"])
        moved.unlink()
        self.assertEqual(self.download([watch]), ["skipped"])
        self.assertFalse(original.exists())
        self.assertEqual(self.download([watch], folder=self.root / "Other library"), ["saved"])

    def test_failed_and_canceled_downloads_can_be_retried(self):
        watch = f"https://www.youtube.com/watch?v={FIRST}"

        def failed(url, directory, emit, stop):
            save_audio(url, directory, emit, stop)
            raise RuntimeError("Conversion failed")

        def canceled(url, directory, emit, stop):
            save_audio(url, directory, emit, stop)
            stop.set()

        self.assertEqual(self.download([watch], failed), ["error"])
        self.assertEqual(self.download([watch], canceled), [])
        self.assertEqual(list(self.folder.glob("*.mp3")), [])
        self.assertEqual(self.download([watch]), ["saved"])

    def test_rename_migrates_legacy_id_before_it_disappears(self):
        source = self.folder / f"Old Recording [HD] [{SECOND}].mp3"
        source.write_bytes(b"existing recording")
        preview = preview_renames(self.folder, "brackets")
        self.assertEqual([(p.source, p.target, p.status) for p in preview],
                         [(source.name, "Old Recording.mp3", "Ready")])
        result = apply_renames(self.folder, preview)
        self.assertEqual(result[0].status, "Renamed")
        self.assertFalse(source.exists())
        self.assertEqual((self.folder / "Old Recording.mp3").read_bytes(), b"existing recording")
        self.assertEqual(self.download([f"https://youtube.com/shorts/{SECOND}"]), ["skipped"])

    def test_preview_leaves_directory_contents_intact(self):
        source = self.folder / "Café – Op. 2 [demo] finale (Live) [HQ].mp3"
        source.write_bytes(b"original audio")
        (self.folder / "Notes [extra].txt").write_bytes(b"notes")
        before = {p.name: p.read_bytes() for p in self.folder.iterdir()}
        preview = preview_renames(self.folder, "brackets")
        self.assertEqual([(p.source, p.target, p.status) for p in preview],
                         [(source.name, "Café – Op. 2 finale (Live).mp3", "Ready")])
        self.assertEqual({p.name: p.read_bytes() for p in self.folder.iterdir()}, before)

    def test_literal_and_parentheses_modes_preserve_other_text(self):
        source = self.folder / "Cut [Live] (1) take.v1+.mp3"
        source.write_bytes(b"cut")
        cases = [
            ("text", ".v1+", "Cut [Live] (1) take.mp3"),
            ("parentheses", "", "Cut [Live] take.v1+.mp3"),
        ]
        for mode, text, target in cases:
            with self.subTest(mode=mode):
                preview = preview_renames(self.folder, mode, text)
                self.assertEqual([(p.source, p.target, p.status) for p in preview],
                                 [(source.name, target, "Ready")])

    def test_empty_stem_and_no_match_leave_files_intact(self):
        names = ["[wipe me].mp3", "Untouched (live).mp3"]
        for name in names:
            (self.folder / name).write_bytes(name.encode())
        with self.assertRaises(ValueError):
            preview_renames(self.folder, "text", "")
        preview = preview_renames(self.folder, "brackets")
        statuses = {p.source: p.status for p in preview}
        self.assertEqual(statuses[names[1]], "Unchanged")
        self.assertNotEqual(statuses[names[0]], "Ready")
        results = apply_renames(self.folder, preview)
        self.assertNotIn("Renamed", [p.status for p in results])
        for name in names:
            self.assertEqual((self.folder / name).read_bytes(), name.encode())

    def test_colliding_targets_and_new_files_survive_partial_batch(self):
        names = ["One [a].mp3", "One [b].mp3", "Two [HQ].mp3", "Three [HQ].mp3"]
        for name in names:
            (self.folder / name).write_bytes(name.encode())
        preview = preview_renames(self.folder, "brackets")
        statuses = {p.source: p.status for p in preview}
        for duplicate in names[:2]:
            self.assertNotEqual(statuses[duplicate], "Ready")
        self.assertEqual(statuses["Two [HQ].mp3"], "Ready")
        (self.folder / "Two.mp3").write_bytes(b"arrived after preview")
        result = apply_renames(self.folder, preview)
        completed = [p.source for p in result if p.status == "Renamed"]
        self.assertEqual(completed, ["Three [HQ].mp3"])
        self.assertEqual((self.folder / "Three.mp3").read_bytes(), b"Three [HQ].mp3")
        self.assertFalse((self.folder / "Three [HQ].mp3").exists())
        self.assertEqual((self.folder / "Two.mp3").read_bytes(), b"arrived after preview")
        for name in names[:3]:
            self.assertEqual((self.folder / name).read_bytes(), name.encode())

    def test_replaced_source_cannot_be_renamed_with_stale_preview(self):
        source = self.folder / "Title [old tag].mp3"
        source.write_bytes(b"original")
        preview = preview_renames(self.folder, "brackets")
        replacement = self.root / "new.mp3"
        replacement.write_bytes(b"new file")
        replacement.replace(source)
        results = apply_renames(self.folder, preview)
        self.assertNotEqual(results[0].status, "Renamed")
        self.assertFalse((self.folder / "Title.mp3").exists())
        self.assertEqual(source.read_bytes(), b"new file")


if __name__ == "__main__":
    unittest.main()
