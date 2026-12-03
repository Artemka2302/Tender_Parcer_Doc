from __future__ import annotations

import os
import re
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path, PurePosixPath


class ArchiveError(RuntimeError):
    pass


class ArchiveSecurityError(ArchiveError):
    pass


class ArchivePasswordRequired(ArchiveError):
    pass


@dataclass(frozen=True)
class ArchiveEntry:
    path: str
    size: int
    is_directory: bool
    encrypted: bool


@dataclass(frozen=True)
class ExtractedArchive:
    files: list[Path]
    total_bytes: int


ARCHIVE_SUFFIXES = {".zip", ".rar", ".7z"}


def is_archive(path: Path) -> bool:
    return path.suffix.lower() in ARCHIVE_SUFFIXES


def extract_archive(
    archive: Path,
    destination: Path,
    *,
    max_files: int,
    max_unpacked_bytes: int,
    timeout_seconds: int,
) -> ExtractedArchive:
    executable = shutil.which("7zz") or shutil.which("7z")
    if executable is None:
        raise ArchiveError("7-Zip executable is not installed")

    entries = _list_entries(executable, archive, timeout_seconds)
    files = [entry for entry in entries if not entry.is_directory]
    if any(entry.encrypted for entry in files):
        raise ArchivePasswordRequired("archive is encrypted or password-protected")
    if len(files) > max_files:
        raise ArchiveSecurityError(f"archive has {len(files)} files; limit is {max_files}")

    total = sum(entry.size for entry in files)
    if total > max_unpacked_bytes:
        raise ArchiveSecurityError(
            f"archive expands to {total} bytes; limit is {max_unpacked_bytes}"
        )
    for entry in entries:
        _validate_member_path(entry.path)

    destination.mkdir(parents=True, exist_ok=False)
    command = [
        executable,
        "x",
        "-y",
        "-bd",
        "-bb0",
        "-sccUTF-8",
        "-p__NO_PASSWORD__",
        f"-o{destination}",
        str(archive),
    ]
    try:
        completed = subprocess.run(
            command,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout_seconds,
            check=False,
        )
    except subprocess.TimeoutExpired as error:
        raise ArchiveError("archive extraction timed out") from error
    if completed.returncode != 0:
        output = (completed.stdout + "\n" + completed.stderr).lower()
        if "wrong password" in output or "encrypted" in output:
            raise ArchivePasswordRequired("archive password is required")
        raise ArchiveError(f"7-Zip extraction failed with code {completed.returncode}")

    root = destination.resolve()
    extracted_files: list[Path] = []
    actual_total = 0
    for item in destination.rglob("*"):
        if item.is_symlink():
            raise ArchiveSecurityError("archive contains a symbolic link")
        resolved = item.resolve()
        if resolved != root and root not in resolved.parents:
            raise ArchiveSecurityError("archive extracted outside destination")
        if item.is_file():
            actual_total += item.stat().st_size
            extracted_files.append(item)

    if len(extracted_files) > max_files or actual_total > max_unpacked_bytes:
        raise ArchiveSecurityError("actual extracted content exceeds configured limits")
    return ExtractedArchive(files=sorted(extracted_files), total_bytes=actual_total)


def _list_entries(executable: str, archive: Path, timeout_seconds: int) -> list[ArchiveEntry]:
    try:
        completed = subprocess.run(
            [executable, "l", "-slt", "-bd", "-sccUTF-8", str(archive)],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout_seconds,
            check=False,
        )
    except subprocess.TimeoutExpired as error:
        raise ArchiveError("archive listing timed out") from error
    if completed.returncode != 0:
        raise ArchiveError(f"7-Zip could not read archive (code {completed.returncode})")

    blocks = re.split(r"\n\s*\n", completed.stdout.replace("\r\n", "\n"))
    entries: list[ArchiveEntry] = []
    after_separator = False
    for block in blocks:
        if "----------" in block:
            after_separator = True
            block = block.split("----------", 1)[1]
        if not after_separator:
            continue
        values: dict[str, str] = {}
        for line in block.splitlines():
            if " = " in line:
                key, value = line.split(" = ", 1)
                values[key.strip()] = value.strip()
        path = values.get("Path")
        if not path:
            continue
        entries.append(
            ArchiveEntry(
                path=path,
                size=int(values.get("Size", "0") or 0),
                is_directory=values.get("Folder") == "+",
                encrypted=values.get("Encrypted") == "+",
            )
        )
    return entries


def _validate_member_path(value: str) -> None:
    normalized = value.replace("\\", "/")
    path = PurePosixPath(normalized)
    if path.is_absolute() or ".." in path.parts:
        raise ArchiveSecurityError(f"unsafe archive member path: {value}")
    if re.match(r"^[a-zA-Z]:", normalized) or normalized.startswith("//"):
        raise ArchiveSecurityError(f"unsafe archive member path: {value}")
    if any(part in {"", "."} for part in path.parts):
        raise ArchiveSecurityError(f"invalid archive member path: {value}")
    if os.path.commonpath(["/safe", f"/safe/{normalized}"]) != "/safe":
        raise ArchiveSecurityError(f"unsafe archive member path: {value}")
