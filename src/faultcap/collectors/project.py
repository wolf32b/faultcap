"""Locate the project and fingerprint its manifests."""

from __future__ import annotations

import hashlib
from collections.abc import Iterable
from pathlib import Path
from typing import TYPE_CHECKING

from faultcap.config import CONFIG_NAME

if TYPE_CHECKING:
    from faultcap.schema import FileDigest

_MARKERS = (
    CONFIG_NAME,
    ".git",
    "pyproject.toml",
    "package.json",
    "setup.py",
    "requirements.txt",
    "go.mod",
    "pom.xml",
    "build.gradle",
    "build.gradle.kts",
    "gradle.lockfile",
)
_MAX_MANIFEST_BYTES = 50_000_000


def find_project(start: Path) -> Path:
    """Walk up to the nearest directory that looks like a project root."""
    start = start.resolve()
    try:
        home: Path | None = Path.home().resolve()
    except (RuntimeError, OSError):
        home = None
    for directory in (start, *start.parents):
        # Dotfile repositories make the home directory look like a project.
        if directory == home and directory != start:
            break
        if any((directory / marker).exists() for marker in _MARKERS):
            return directory
    return start


def digest_files(project: Path, names: Iterable[str]) -> list[FileDigest]:
    """Hash manifests with normalised line endings, so checkouts compare equal."""
    from faultcap.schema import FileDigest  # slow to import, and not needed to find a project

    found = []
    for name in sorted(set(names)):
        path = project / name
        try:
            if not path.is_file() or path.stat().st_size > _MAX_MANIFEST_BYTES:
                continue
            content = path.read_bytes().replace(b"\r\n", b"\n")
        except OSError:
            continue
        found.append(FileDigest(path=name, sha256=hashlib.sha256(content).hexdigest()))
    return found
