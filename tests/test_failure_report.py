"""Exercise retry playlists through the batch entry point without network access."""

from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
import unittest
from unittest.mock import patch

import engine


FIRST = "https://youtu.be/QaFail00001?t=17"
SECOND = "https://www.youtube.com/watch?v=QaFail00002&list=original"
GOOD = "https://www.youtube.com/shorts/QaGood00001"


def save_track(url, directory, emit, stop):
    (directory / f"Audio [{engine.video_id(url)}].mp3").write_bytes(b"audio")


def fail_track(url, directory, emit, stop):
    raise RuntimeError("Download failed")


class FailureReportTests(unittest.TestCase):
    def setUp(self):
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.output = self.root / "output"
        self.playlist = self.root / "my playlist.txt"
        lookup = patch.object(engine, "_fallback_title", return_value="")
        self.fallback_title = lookup.start()
        self.addCleanup(lookup.stop)

    def batch(self, downloader, source=None):
        events = []
        with (
            patch.object(engine, "_download", side_effect=downloader),
            patch.object(engine.importlib.util, "find_spec", return_value=True),
            patch.object(engine.shutil, "which", return_value="/usr/bin/tool"),
        ):
            engine.run_batch(source or self.playlist, self.output,
                             lambda kind, value: events.append((kind, value)), Event())
        return events

    def report(self, events):
        paths = [Path(value) for kind, value in events if kind == "failure_report"]
        self.assertEqual(len(paths), 1, events)
        path = paths[0]
        self.assertTrue(path.is_absolute() and path.is_relative_to(self.root))
        self.assertTrue(path.is_file())
        return path

    def assert_no_report(self, events):
        self.assertNotIn("failure_report", [kind for kind, value in events])
        other_text_files = [p for p in self.root.rglob("*.txt")
                            if p != self.playlist and p.name != engine.HISTORY_FILENAME]
        self.assertEqual(other_text_files, [])

    def test_report_lists_original_failed_links_in_order_and_optional_title(self):
        invalid_url = "https://www.youtube.com/watch?v=typo"
        non_link = "check the microphone recording"
        duplicate = "https://www.youtube.com/watch?v=QaFail00001"
        entries = [FIRST, non_link, GOOD, invalid_url, SECOND, duplicate]
        self.playlist.write_text("\n".join(entries), encoding="utf-8")

        def download(url, directory, emit, stop):
            if engine.video_id(url) == engine.video_id(FIRST):
                emit("title", "Démo — live")
                raise RuntimeError("Encoding failed")
            if engine.video_id(url) == engine.video_id(SECOND):
                raise RuntimeError("Video unavailable")
            save_track(url, directory, emit, stop)

        events = self.batch(download)
        kinds = [kind for kind, _ in events]
        self.assertEqual(kinds.count("error"), 4)
        self.assertEqual(kinds.count("saved"), 1)
        self.assertEqual(kinds.count("skipped"), 1)
        report = self.report(events).read_text(encoding="utf-8")
        lines = [line for line in report.splitlines() if line.strip()]
        self.assertEqual([line for line in lines if not line.startswith("#")],
                         [FIRST, invalid_url, SECOND])
        self.assertEqual(lines[lines.index(FIRST) - 1], "# Démo — live")
        self.assertNotIn(non_link, report)

    def test_history_skips_and_non_link_errors_create_no_report(self):
        self.playlist.write_text(GOOD, encoding="utf-8")
        self.assert_no_report(self.batch(save_track))
        self.playlist.write_text(f"# Already saved\n{GOOD}\nnot a URL", encoding="utf-8")
        events = self.batch(fail_track)
        kinds = [kind for kind, _ in events]
        self.assertIn("skipped", kinds)
        self.assertIn("error", kinds)
        self.assert_no_report(events)

    def test_history_write_failure_keeps_published_audio_off_retry_playlist(self):
        self.playlist.write_text(GOOD, encoding="utf-8")
        with patch.object(engine.DownloadHistory, "record", side_effect=OSError("Disk full")):
            events = self.batch(save_track)
        self.assertIn("saved", [kind for kind, _ in events])
        self.assert_no_report(events)
        self.assertEqual([p.read_bytes() for p in self.output.glob("*.mp3")], [b"audio"])

    def test_title_lookup_only_runs_for_untitled_failures(self):
        self.playlist.write_text(f"{FIRST}\n{SECOND}", encoding="utf-8")
        self.fallback_title.return_value = "Second song"

        def fail(url, directory, emit, stop):
            if engine.video_id(url) == engine.video_id(FIRST):
                emit("title", "Song one")
            raise RuntimeError("Unavailable")

        lines = self.report(self.batch(fail)).read_text(encoding="utf-8").splitlines()
        self.fallback_title.assert_called_once_with("https://www.youtube.com/watch?v=QaFail00002")
        self.assertEqual(lines[lines.index(FIRST) - 1], "# Song one")
        self.assertEqual(lines[lines.index(SECOND) - 1], "# Second song")

    def test_multiline_title_cannot_add_links_to_retry_playlist(self):
        self.playlist.write_text(FIRST, encoding="utf-8")

        def fail(url, directory, emit, stop):
            emit("title", f"Encore\n{GOOD}")
            raise RuntimeError("Could not convert")

        lines = self.report(self.batch(fail)).read_text(encoding="utf-8").splitlines()
        self.assertEqual([line for line in lines if line and not line.startswith("#")], [FIRST])
        self.assertTrue(any(line.startswith("#") and "Encore" in line for line in lines))

    def test_stopped_batch_excludes_current_and_unprocessed_links(self):
        def interrupt(url, directory, emit, stop):
            if engine.video_id(url) == engine.video_id(FIRST):
                raise RuntimeError("Video unavailable")
            emit("title", "Stopped mid-track")
            stop.set()

        self.playlist.write_text(f"{SECOND}\n{GOOD}", encoding="utf-8")
        self.assert_no_report(self.batch(interrupt))
        self.playlist.write_text(f"{FIRST}\n{SECOND}\n{GOOD}", encoding="utf-8")
        lines = self.report(self.batch(interrupt)).read_text(encoding="utf-8").splitlines()
        self.assertEqual([line for line in lines if line and not line.startswith("#")], [FIRST])
        self.assertFalse(any("Stopped mid-track" in line for line in lines))

    def test_retry_keeps_source_and_previous_reports_intact(self):
        self.playlist.write_text(f"# My originals\n{FIRST}\n{SECOND}\n", encoding="utf-8")
        original = self.playlist.read_bytes()
        first_report = self.report(self.batch(fail_track))
        original_report = first_report.read_bytes()

        def retry(url, directory, emit, stop):
            if engine.video_id(url) == engine.video_id(FIRST):
                return save_track(url, directory, emit, stop)
            raise RuntimeError("Still unavailable")

        second_report = self.report(self.batch(retry, first_report))
        self.assertNotEqual(second_report, first_report)
        self.assertEqual(self.playlist.read_bytes(), original)
        self.assertEqual(first_report.read_bytes(), original_report)
        lines = second_report.read_text(encoding="utf-8").splitlines()
        self.assertEqual([line for line in lines if line and not line.startswith("#")], [SECOND])


if __name__ == "__main__":
    unittest.main()
