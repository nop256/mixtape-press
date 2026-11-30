"""Read a text playlist and save finished MP3s to a local folder (Linux)."""

import fcntl
import importlib.util
import os
import re
import selectors
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
from collections.abc import Callable, Iterable
from contextlib import contextmanager
from pathlib import Path
from threading import Event
from urllib.parse import parse_qs, urlsplit

Emit = Callable[[str, str], None]
VIDEO_ID = r"[A-Za-z0-9_-]{11}"
FILE_ID = re.compile(rf" \[({VIDEO_ID})\]\.(?i:mp3)\Z")
HISTORY_FILENAME = ".mixtape-press-history.txt"


def video_id(link: str) -> str:
    """Accept individual video links, including a watch link copied from a mix."""
    if any(char.isspace() for char in link):
        raise ValueError("Use one YouTube video link per line.")
    url = urlsplit(link if "://" in link else "https://" + link)
    if url.scheme not in {"https", "http"} or url.username is not None:
        raise ValueError("Expected a YouTube video link.")
    host = url.hostname
    path = url.path.rstrip("/")
    candidate = ""
    if host in {"youtu.be", "www.youtu.be"}:
        candidate = path.removeprefix("/")
    elif host in {"youtube.com", "www.youtube.com", "m.youtube.com", "music.youtube.com",
                  "www.youtube-nocookie.com", "youtube-nocookie.com"}:
        if path == "/watch":
            candidate = parse_qs(url.query).get("v", [""])[0]
        elif path == "/playlist":
            raise ValueError("Add each video on its own line instead of a YouTube playlist URL.")
        else:
            parts = path.split("/")
            if len(parts) == 3 and parts[1] in {"shorts", "embed", "live", "v"}:
                candidate = parts[2]
    if not re.fullmatch(VIDEO_ID, candidate):
        raise ValueError("Expected a link to an individual YouTube video.")
    return candidate


@contextmanager
def _lock_output(output: Path):
    output.mkdir(parents=True, exist_ok=True)
    directory = os.open(output, os.O_RDONLY | os.O_DIRECTORY)
    try:
        try:
            fcntl.flock(directory, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise RuntimeError("Another batch is using this output folder.") from exc
        yield directory
    finally:
        os.close(directory)


class DownloadHistory:
    """A plain-text set for use while the output folder lock is held."""

    def __init__(self, path: Path, directory_fd: int):
        self.path = path
        self._directory_fd = directory_fd
        self._ids = {}
        try:
            fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
        except FileNotFoundError:
            return
        with os.fdopen(fd, "rb") as source:
            if not stat.S_ISREG(os.fstat(source.fileno()).st_mode):
                raise ValueError(f"Expected a regular file at {path}.")
            for number, raw in enumerate(source, start=1):
                identifier = raw.removesuffix(b"\n").removesuffix(b"\r").decode("ascii", "replace")
                if not re.fullmatch(VIDEO_ID, identifier):
                    raise ValueError(f"Invalid YouTube ID on line {number} of {path}.")
                self._ids[identifier] = None

    def __contains__(self, identifier):
        return identifier in self._ids

    def _record_all(self, identifiers: Iterable[str]):
        new = sorted(set(identifiers) - self._ids.keys())
        if not new and self.path.exists():
            return
        # A complete snapshot is published in one rename. Even a full disk or a
        # crash during writing leaves the previous plain-text history readable.
        pending = tempfile.NamedTemporaryFile(dir=self.path.parent, prefix=".mixtape-history-",
                                              delete=False)
        try:
            with pending as stream:
                for identifier in self._ids:
                    stream.write(identifier.encode("ascii") + b"\n")
                for identifier in new:
                    stream.write(identifier.encode("ascii") + b"\n")
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(pending.name, self.path)
            self._ids.update(dict.fromkeys(new))
            os.fsync(self._directory_fd)
        finally:
            Path(pending.name).unlink(missing_ok=True)

    def record(self, identifier: str):
        """Call after publishing a download or before stripping its ID from a filename."""
        if not re.fullmatch(VIDEO_ID, identifier):
            raise ValueError("Expected an 11-character YouTube video ID.")
        if identifier not in self._ids:
            self._record_all([identifier])


@contextmanager
def locked_library(output: Path):
    """Lock, load history, and recover IDs from existing completed downloads."""
    output = Path(output).expanduser().resolve()
    with _lock_output(output) as directory_fd:
        history = DownloadHistory(output / HISTORY_FILENAME, directory_fd)
        recovered = set()
        for path in output.iterdir():
            match = FILE_ID.search(path.name)
            if match and match[1] not in history:
                try:
                    info = path.lstat()
                except FileNotFoundError:
                    continue
                if stat.S_ISREG(info.st_mode) and info.st_size:
                    recovered.add(match[1])
        history._record_all(recovered)
        yield history


def _download(url: str, directory: Path, emit: Emit, stop: Event) -> None:
    command = [
        sys.executable, "-m", "yt_dlp", "--ignore-config", "--no-playlist",
        "--js-runtimes", "node", "--no-simulate", "--encoding", "utf-8",
        "--format", "bestaudio/best[acodec!=none]", "--extract-audio",
        "--audio-format", "mp3", "--audio-quality", "0", "--embed-metadata",
        "--abort-on-unavailable-fragments", "--match-filters", "!is_live & !is_upcoming",
        "--socket-timeout", "30", "--windows-filenames",
        "--output", "%(title).160B [%(id)s].%(ext)s",
        "--newline", "--color", "never", "--progress", "--progress-delta", "0.5",
        "--progress-template", "download:PERCENT %(progress._percent_str)s",
        "--print", "before_dl:[DOWNLOADING]", "--print", "post_process:[CONVERTING]",
        "--", url,
    ]
    emit("status", "Finding the best available audio…")
    last_error = ""

    def handle(line: bytes) -> None:
        nonlocal last_error
        message = line.decode("utf-8", "replace").strip()
        if message.startswith("PERCENT "):
            percent = message.removeprefix("PERCENT ").strip().removesuffix("%")
            if re.fullmatch(r"\d+(?:\.\d+)?", percent):
                emit("progress", percent)
        elif message == "[DOWNLOADING]":
            emit("status", "Downloading audio…")
        elif message == "[CONVERTING]":
            emit("status", "Converting to MP3…")
        elif message.startswith("ERROR:"):
            last_error = message.removeprefix("ERROR:").strip()

    with subprocess.Popen(command, cwd=directory, stdin=subprocess.DEVNULL,
                          stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                          start_new_session=True) as process:
        try:
            # A selector keeps Stop responsive while YouTube or FFmpeg is silent.
            with selectors.DefaultSelector() as selector:
                selector.register(process.stdout, selectors.EVENT_READ)
                remainder = b""
                while not stop.is_set():
                    if not selector.select(timeout=0.2):
                        continue
                    chunk = os.read(process.stdout.fileno(), 65536)
                    if not chunk:
                        handle(remainder)
                        break
                    *lines, remainder = (remainder + chunk).split(b"\n")
                    for line in lines:
                        handle(line)
            while process.poll() is None and not stop.wait(0.1):
                pass
        finally:
            if stop.is_set() or process.returncode is None:
                # FFmpeg and the JS runtime share this process group.
                try:
                    os.killpg(process.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                process.wait()
        if process.returncode and not stop.is_set():
            raise RuntimeError(last_error or f"The downloader exited with code {process.returncode}.")


def run_batch(playlist: Path, output: Path, emit: Emit, stop: Event) -> None:
    """Emit UI events as items finish. Invalid or inaccessible links are per-item errors."""
    if importlib.util.find_spec("yt_dlp") is None:
        raise RuntimeError("yt-dlp is missing from the application's Python environment.")
    for tool in ("ffmpeg", "ffprobe"):
        if not shutil.which(tool):
            raise RuntimeError(f"Install FFmpeg with {tool} available on PATH.")
    output = Path(output).expanduser().resolve()
    seen = set()
    saved = skipped = errors = 0
    with Path(playlist).expanduser().open("rb") as source, locked_library(output) as history:
        for number, raw_line in enumerate(source, start=1):
            if stop.is_set():
                break
            try:
                line = raw_line.decode("utf-8-sig").strip()
            except UnicodeDecodeError:
                emit("track", f"Line {number}")
                emit("error", f"Line {number} contains invalid text. Save the playlist as UTF-8.")
                errors += 1
                continue
            if not line or line.startswith("#"):
                continue
            try:
                identifier = video_id(line)
            except ValueError as exc:
                emit("track", f"Line {number}")
                emit("error", f"Line {number}: {exc}")
                errors += 1
                continue
            url = f"https://www.youtube.com/watch?v={identifier}"
            emit("track", url)
            if identifier in seen:
                skipped += 1
                emit("skipped", f"Repeated link on line {number}")
                continue
            seen.add(identifier)
            if identifier in history:
                skipped += 1
                emit("skipped", f"Previously downloaded · {identifier}")
                continue
            try:
                with tempfile.TemporaryDirectory(dir=output, prefix=".mixtape-press-") as stage:
                    _download(url, Path(stage), emit, stop)
                    if stop.is_set():
                        break
                    tracks = list(Path(stage).glob("*.mp3"))
                    if len(tracks) != 1 or not tracks[0].stat().st_size:
                        raise RuntimeError("No finished audio was available. Live and upcoming streams need to finish first.")
                    track = tracks[0]
                    destination = output / track.name
                    if os.path.lexists(destination):
                        raise RuntimeError(f"A file already exists at {destination.name}. Move it aside to retry.")
                    track.rename(destination)
                    try:
                        history.record(identifier)
                    except OSError as exc:
                        raise RuntimeError(
                            f"Saved {destination.name}. History update failed ({exc}). "
                            "Leave the file in this folder and rerun the batch to restore its history."
                        ) from exc
                saved += 1
                emit("saved", destination.name)
            except (RuntimeError, OSError) as exc:
                errors += 1
                emit("error", f"Line {number}: {exc}")
    if stop.is_set():
        heading = "Stopped"
    elif not (saved or skipped or errors):
        heading = "No links found"
    else:
        heading = "Finished"
    emit("summary", f"{heading} · {saved} saved · {skipped} skipped · {errors} failed")
