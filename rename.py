"""Preview and apply MP3 filename changes within one output folder."""

import ctypes
import errno
import os
import stat
from collections import Counter
from dataclasses import dataclass, replace
from pathlib import Path

from engine import locked_library


_renameat2 = getattr(ctypes.CDLL(None, use_errno=True), "renameat2", None)
_AT_FDCWD = -100
_RENAME_NOREPLACE = 1


@dataclass(frozen=True)
class RenameItem:
    source: str
    target: str
    status: str
    identity: tuple[int, int, int, int]


def _kept_parts(stem: str, mode: str, text: str) -> list[str]:
    if mode == "text":
        return stem.split(text)
    opening, closing = ("[", "]") if mode == "brackets" else ("(", ")")
    parts = []
    depth = start = group_start = 0
    for index, char in enumerate(stem):
        if char == opening:
            if depth == 0:
                group_start = index
            depth += 1
        elif char == closing and depth:
            depth -= 1
            if depth == 0:
                parts.append(stem[start:group_start])
                start = index + 1
    parts.append(stem[start:])
    return parts


def _clean_stem(stem: str, mode: str, text: str) -> str:
    parts = _kept_parts(stem, mode, text)
    if len(parts) == 1:
        return stem
    cleaned = parts[0]
    for part in parts[1:]:
        if cleaned[-1:].isspace() and part[:1].isspace():
            cleaned = cleaned.rstrip() + " " + part.lstrip()
        else:
            cleaned += part
    return cleaned.strip()


def _identity(info: os.stat_result) -> tuple[int, int, int, int]:
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns


def preview_renames(folder: Path, mode: str, text: str = "") -> list[RenameItem]:
    if mode not in {"brackets", "parentheses", "text"}:
        raise ValueError("Choose a filename pattern.")
    if mode == "text" and not text:
        raise ValueError("Enter the text to remove.")
    items = []
    for path in sorted(folder.iterdir(), key=lambda p: (p.name.casefold(), p.name)):
        if path.suffix.lower() != ".mp3":
            continue
        try:
            info = path.lstat()
        except FileNotFoundError:
            continue
        if not stat.S_ISREG(info.st_mode):
            continue
        cleaned = _clean_stem(path.stem, mode, text)
        target = cleaned + path.suffix
        if target == path.name:
            status = "Unchanged"
        elif not cleaned or cleaned in {".", ".."}:
            status = "Empty name"
        elif os.path.lexists(folder / target):
            status = "Name already exists"
        else:
            status = "Ready"
        items.append(RenameItem(path.name, target, status, _identity(info)))
    counts = Counter(item.target for item in items if item.status == "Ready")
    return [
        replace(item, status="Multiple files would share this name")
        if item.status == "Ready" and counts[item.target] > 1 else item
        for item in items
    ]


def _rename_without_overwrite(source: Path, target: Path) -> None:
    # Linux renameat2(RENAME_NOREPLACE) also protects a target created after preview.
    if _renameat2 is not None:
        result = _renameat2(_AT_FDCWD, os.fsencode(source),
                            _AT_FDCWD, os.fsencode(target), _RENAME_NOREPLACE)
        if result == 0:
            return
        error = ctypes.get_errno()
        if error not in {errno.ENOSYS, errno.EINVAL, errno.EOPNOTSUPP}:
            raise OSError(error, os.strerror(error), target)
    # Older libc/filesystems can publish the new name with an exclusive hard link.
    os.link(source, target, follow_symlinks=False)
    try:
        source.unlink()
    except OSError:
        if source.exists() and target.samefile(source):
            target.unlink()
        raise


def apply_renames(folder: Path, items: list[RenameItem]) -> list[RenameItem]:
    """Apply the displayed plan, checking each source again under the folder lock."""
    if not folder.is_dir():
        raise FileNotFoundError("The selected folder is no longer available.")
    results = []
    with locked_library(folder):
        for item in items:
            if item.status != "Ready":
                results.append(item)
                continue
            source, target = folder / item.source, folder / item.target
            if (source.name != item.source or target.name != item.target
                    or source.suffix.lower() != ".mp3" or target.suffix != source.suffix):
                raise ValueError("Invalid MP3 filename in preview.")
            try:
                current = source.lstat()
                if not stat.S_ISREG(current.st_mode) or _identity(current) != item.identity:
                    status = "File changed since preview"
                else:
                    _rename_without_overwrite(source, target)
                    status = "Renamed"
            except FileExistsError:
                status = "Name already exists"
            except FileNotFoundError:
                status = "File no longer exists"
            except OSError as exc:
                status = exc.strerror or str(exc)
            results.append(replace(item, status=status))
    return results
