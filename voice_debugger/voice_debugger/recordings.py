"""Read Home Assistant's Assist debug WAVs from one dedicated directory."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass, field
import hashlib
import os
from pathlib import Path
import re
import stat
import time
from typing import BinaryIO
import wave


_DEVICE_ID = re.compile(r"[0-9a-f]{32}")
_RUN_DIR = re.compile(r"[0-9]+")
_CLIP = re.compile(r"(?:00_(?P<wake>wake)|01_stt)-(?P<label>[^/]+)\.wav")
_DIRECTORY_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
_FILE_FLAGS = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
_IGNORE_RECENT_SECONDS = 8
_MAX_RECORDINGS = 100
_Identity = tuple[int, int, int, int]


@dataclass(frozen=True, slots=True)
class Clip:
    id: str
    stage: str
    label: str
    path: Path  # Relative to the configured recording directory.
    modified: float
    _identity: _Identity | None = field(default=None, repr=False)


@dataclass(frozen=True, slots=True)
class Recording:
    id: str
    pipeline: str
    device_id: str | None
    clips: tuple[Clip, ...]
    modified: float


def _identifier(path: Path) -> str:
    return hashlib.blake2s(os.fsencode(path), digest_size=16).hexdigest()


def _identity(info: os.stat_result) -> _Identity:
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns


@contextmanager
def _open_directory(path: Path | str, *, parent: int | None = None) -> Iterator[int]:
    fd = os.open(path, _DIRECTORY_FLAGS, dir_fd=parent)
    try:
        yield fd
    finally:
        os.close(fd)


@contextmanager
def _recording_directory(root: Path, path: Path) -> Iterator[tuple[int, int]]:
    """Keep the run and its parent open so rename races cannot redirect file access."""
    parts = path.parts
    if (len(parts) not in (2, 3) or path.is_absolute() or ".." in parts
            or not _RUN_DIR.fullmatch(parts[-1])
            or (len(parts) == 3 and not _DEVICE_ID.fullmatch(parts[0]))):
        raise FileNotFoundError("Unknown recording")
    with ExitStack() as directories:
        pipeline_fd = directories.enter_context(_open_directory(root))
        for part in parts[:-1]:
            pipeline_fd = directories.enter_context(_open_directory(part, parent=pipeline_fd))
        recording_fd = directories.enter_context(_open_directory(parts[-1], parent=pipeline_fd))
        yield pipeline_fd, recording_fd


def _is_recording(info: os.stat_result) -> bool:
    return stat.S_ISREG(info.st_mode) and info.st_nlink == 1


def _read_file(name: str, parent: int) -> BinaryIO:
    fd = os.open(name, _FILE_FLAGS, dir_fd=parent)
    handle = os.fdopen(fd, "rb")
    if not _is_recording(os.fstat(fd)):
        handle.close()
        raise FileNotFoundError("Unknown recording")
    return handle


def _inspect_clip(path: Path, parent: int) -> Clip | None:
    match = _CLIP.fullmatch(path.name)
    if match is None:
        return None
    try:
        with _read_file(path.name, parent) as handle:
            original = os.fstat(handle.fileno())
            with wave.open(handle) as audio:
                frames = audio.getnframes()
                if (not frames or audio.getsampwidth() != 2 or audio.getnchannels() != 1
                        or audio.getframerate() != 16000 or audio.getcomptype() != "NONE"):
                    return None
                # A truncated WAV may still declare a valid header. Check the end without reading all of it.
                audio.setpos(frames - 1)
                if len(audio.readframes(1)) != 2 or _identity(original) != _identity(os.fstat(handle.fileno())):
                    return None
    except (OSError, EOFError, ValueError, wave.Error):
        return None
    return Clip(_identifier(path), "wake" if match["wake"] else "stt", match["label"], path,
                original.st_mtime, _identity(original))


def _scan_pipeline(pipeline_fd: int, path: Path, device_id: str | None) -> Iterator[Recording]:
    for run in os.listdir(pipeline_fd):
        if not _RUN_DIR.fullmatch(run):
            continue
        run_path = path / run
        try:
            with _open_directory(run, parent=pipeline_fd) as run_fd:
                valid_clips = (_inspect_clip(run_path / name, run_fd) for name in os.listdir(run_fd))
                clips = tuple(sorted((clip for clip in valid_clips if clip), key=lambda clip: clip.path.name))
        except OSError:
            continue
        if clips:
            yield Recording(_identifier(run_path), path.name, device_id, clips,
                            max(clip.modified for clip in clips))


def scan(root: Path) -> list[Recording]:
    """List the latest recognizable runs from Assist's two recording layouts."""
    recordings = []
    try:
        with _open_directory(root) as root_fd:
            for name in os.listdir(root_fd):
                try:
                    with _open_directory(name, parent=root_fd) as directory_fd:
                        recordings.extend(_scan_pipeline(directory_fd, Path(name), None))
                        if _DEVICE_ID.fullmatch(name):
                            for pipeline in os.listdir(directory_fd):
                                try:
                                    with _open_directory(pipeline, parent=directory_fd) as pipeline_fd:
                                        recordings.extend(_scan_pipeline(pipeline_fd, Path(name, pipeline), name))
                                except OSError:
                                    continue
                except OSError:
                    continue
    except FileNotFoundError:
        return []
    return sorted(recordings, key=lambda run: (run.modified, run.id), reverse=True)[:_MAX_RECORDINGS]


def open_clip(root: Path, clip: Clip) -> BinaryIO:
    """Open only the file observed during the scan, including after a rename or rewrite."""
    if _CLIP.fullmatch(clip.path.name) is None:
        raise FileNotFoundError("Unknown recording")
    with _recording_directory(root, clip.path.parent) as (_, run_fd):
        handle = _read_file(clip.path.name, run_fd)
        if _identity(os.fstat(handle.fileno())) == clip._identity:
            return handle
        handle.close()
    raise FileNotFoundError("Recording changed; refresh and try again")


def delete_recording(root: Path, recording: Recording) -> None:
    """Remove an inactive run only if its directory contains exactly the scanned WAVs."""
    if not recording.clips:
        raise FileNotFoundError("Unknown recording")
    if time.time() - recording.modified < _IGNORE_RECENT_SECONDS:
        raise PermissionError("Recording may still be active; refresh and try again in a few seconds")
    path = recording.clips[0].path.parent
    with _recording_directory(root, path) as (pipeline_fd, run_fd):
        if set(os.listdir(run_fd)) != {clip.path.name for clip in recording.clips}:
            raise PermissionError("The run contains files outside the displayed recording")
        for clip in recording.clips:
            info = os.stat(clip.path.name, dir_fd=run_fd, follow_symlinks=False)
            if (_CLIP.fullmatch(clip.path.name) is None or not _is_recording(info)
                    or _identity(info) != clip._identity):
                raise PermissionError("Recording changed; refresh and try again")
        for clip in recording.clips:
            os.unlink(clip.path.name, dir_fd=run_fd)
        # Only remove the directory if the original is still at this path.
        current = os.stat(path.name, dir_fd=pipeline_fd, follow_symlinks=False)
        original = os.fstat(run_fd)
        if (current.st_dev, current.st_ino) == (original.st_dev, original.st_ino):
            os.rmdir(path.name, dir_fd=pipeline_fd)
