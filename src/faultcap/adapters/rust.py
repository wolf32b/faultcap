"""Rust: compiler version, Cargo manifests, panics and compiler diagnostics."""

from __future__ import annotations

import re
from pathlib import Path

from faultcap.adapters.base import Collected, ParsedFailure, Target
from faultcap.collectors.tools import find_tool, query
from faultcap.schema import Runtime

_TOOLCHAIN_FILES = ("rust-toolchain.toml", "rust-toolchain")
_MANIFESTS = ("Cargo.toml", "Cargo.lock", *_TOOLCHAIN_FILES)
_PANIC = re.compile(r"thread '.*?' (?:\(\d+\) )?panicked at (.+)")
_ERROR = re.compile(r"error\[(E[0-9]{4})\]: (.+)")
_SPAN = re.compile(r"(.+):\d+:\d+")


class RustAdapter:
    name = "rust"

    def detect(self, target: Target) -> bool:
        return target.program in {"cargo", "rustc"} or any(
            (target.project / name).is_file() for name in _MANIFESTS
        )

    def collect(self, target: Target) -> Collected:
        executable = find_tool("rustc")
        output = None
        if executable and _can_probe():
            output = query([executable, "--version"], environment={"RUSTUP_AUTO_INSTALL": "0"})
        match = re.match(r"rustc (\d[\w.+-]*)", output or "")
        return Collected(
            runtimes=[Runtime(name="rustc", version=match.group(1) if match else None)],
            manifests=[name for name in _MANIFESTS if (target.project / name).is_file()],
        )

    def parse_failure(self, stdout: str, stderr: str) -> ParsedFailure | None:
        """Keep the first compiler error or the last complete panic in the stream."""
        for text in (stderr, stdout):
            lines = text.splitlines()
            last_panic = None
            for i, line in enumerate(lines):
                if error := _ERROR.fullmatch(line):
                    location = []
                    if i + 1 < len(lines):
                        arrow = lines[i + 1].lstrip()
                        if arrow.startswith("--> "):
                            location = _location(arrow[4:])
                    return ParsedFailure(self.name, error[1], error[2], location)
                if (panic := _PANIC.fullmatch(line)) and (
                    parsed := _panic(panic[1], lines[i + 1 : i + 5])
                ):
                    # A worker can panic without ending the program.
                    last_panic = parsed
            if last_panic:
                return last_panic
        return None


def _can_probe() -> bool:
    """rustup searches from the process working directory, even above the project."""
    # A file can select a local compiler by path. Even a channel can trigger a
    # download on older rustup versions that ignore RUSTUP_AUTO_INSTALL.
    try:
        cwd = Path.cwd()
        for directory in (cwd, *cwd.parents):
            for name in _TOOLCHAIN_FILES:
                try:
                    (directory / name).lstat()
                except FileNotFoundError:
                    continue
                return False
    except OSError:
        return False
    return True


def _location(span: str) -> list[str]:
    """Keep project paths but drop machine-specific prefixes and line and column numbers."""
    match = _SPAN.fullmatch(span)
    if not match:
        return []
    path = match[1].replace("\\", "/").removeprefix("<project>/")
    if path.startswith(("/", "~/", "<tmp>/")) or path[1:3] == ":/":
        path = path.rsplit("/", 1)[-1]
    return [path]


def _panic(header: str, following: list[str]) -> ParsedFailure | None:
    # Look ahead up to four lines for multi-line assertions.
    # Before Rust 1.73 the quoted message, including any assertion details, came first.
    if header.startswith("'"):
        parts: list[str] = []
        for line in [header[1:], *following]:
            message, separator, span = line.rpartition("', ")
            if separator and (location := _location(span)):
                return ParsedFailure("rust", "panic", "\n".join([*parts, message]), location)
            parts.append(line)
        return None

    location = _location(header.removesuffix(":"))
    if not location:
        return None
    details = []
    for line in following:
        if not line or line.startswith(("note: ", "stack backtrace:", "thread '")):
            break
        details.append(line)
    return ParsedFailure("rust", "panic", "\n".join(details), location)
