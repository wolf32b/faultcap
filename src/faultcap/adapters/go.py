"""Go: runtime version, module manifests, panics and test failures."""

from __future__ import annotations

import re

from faultcap.adapters.base import Collected, ParsedFailure, Target
from faultcap.collectors.tools import find_tool, query
from faultcap.schema import Runtime

_MANIFESTS = ("go.mod", "go.sum")
_PANIC = re.compile(r"^[\t ]*panic: (.*)$")
_GOROUTINE = re.compile(r"^goroutine \d+ \[running(?:, locked to thread)?\]:$")
_CALL = re.compile(r"^(\S+)\([^\n]*\)$")
_FRAME = re.compile(r"^\s+(\S.*?\.go):\d+(?: \+0x[\da-f]+)?$", re.I)
_FAIL = re.compile(r"^\s*--- FAIL: (.+?) \(\d+(?:\.\d+)?s\)$")
_TEST_EVENT = re.compile(r"^=== (RUN|NAME|CONT|PAUSE)\s+(.+)$")
_TEST_DIAGNOSTIC = re.compile(r"^\s+(\S.*?\.go):\d+:\s*(.*)$")


class GoAdapter:
    name = "go"

    def detect(self, target: Target) -> bool:
        return target.program == "go" or any(
            (target.project / name).is_file() for name in _MANIFESTS
        )

    def collect(self, target: Target) -> Collected:
        executable = find_tool("go")
        # Even a version probe must not download a different Go toolchain.
        output = (
            query([executable, "version"], environment={"GOTOOLCHAIN": "local"})
            if executable
            else None
        )
        match = re.match(r"go version go(\d[\w.+-]*)\b", output or "")
        return Collected(
            runtimes=[Runtime(name="go", version=match.group(1) if match else None)],
            manifests=[name for name in _MANIFESTS if (target.project / name).is_file()],
        )

    def parse_failure(self, stdout: str, stderr: str) -> ParsedFailure | None:
        """Prefer a panic with its primary stack over a failing test summary."""
        for text in (stderr, stdout):
            if parsed := _panic(text):
                return parsed
        for text in (stdout, stderr):
            if parsed := _tests(text):
                return parsed
        return None


def _path(raw: str) -> str:
    path = raw.replace("\\", "/").removeprefix("<project>/")
    if path.startswith(("/", "~/", "<tmp>/")) or path[1:3] == ":/":
        return path.rsplit("/", 1)[-1]
    return path


def _panic(text: str) -> ParsedFailure | None:
    lines = text.splitlines()
    found = None
    for i, line in enumerate(lines):
        if not (header := _PANIC.fullmatch(line)):
            continue
        # Match only a complete panic with a running goroutine stack. Ordinary
        # logs containing "panic:" must keep the generic fingerprint.
        message = [header[1]]
        start = i + 1
        for index in range(start, min(len(lines), start + 20)):
            detail = lines[index]
            if _GOROUTINE.fullmatch(detail):
                frames = _frames(lines, index + 1)
                if frames:
                    found = ParsedFailure("go", "panic", "\n".join(message).strip(), frames)
                break
            if _PANIC.fullmatch(detail) or detail.startswith("goroutine "):
                break
            if detail.strip() and not detail.startswith("[signal "):
                message.append(detail)
    return found


def _frames(lines: list[str], start: int) -> list[str]:
    frames = []
    for index in range(start, min(start + 100, len(lines) - 1), 2):
        call = _CALL.fullmatch(lines[index])
        frame = _FRAME.fullmatch(lines[index + 1])
        if not call or not frame:
            break
        frames.append(f"{_path(frame[1])}:{call[1]}")
    return frames


def _tests(text: str) -> ParsedFailure | None:
    names: list[str] = []
    # In verbose mode, diagnostics precede the FAIL line. Buffer by test name
    # so passing test output cannot change the fingerprint of a failed test.
    logs: dict[str, list[tuple[str | None, str]]] = {}
    active = None
    for line in text.splitlines():
        if event := _TEST_EVENT.fullmatch(line):
            active = None if event[1] == "PAUSE" else event[2]
        elif fail := _FAIL.fullmatch(line):
            active = fail[1]
            names.append(active)
        elif line.lstrip().startswith(("--- PASS:", "--- SKIP:")):
            active = None
        elif active is not None and (diagnostic := _TEST_DIAGNOSTIC.fullmatch(line)):
            diagnostic_path = _path(diagnostic[1])
            logs.setdefault(active, []).append(
                (diagnostic_path, f"{diagnostic_path}: {diagnostic[2]}")
            )
        elif active is not None and line.startswith(("\t", " ")) and line.strip():
            # Multiline testing.T output contains meaningful assertion values.
            logs.setdefault(active, []).append((None, line.strip()))
        elif line and not line[0].isspace():
            active = None
    if not names:
        return None
    # Parallel tests can report failures in a different order on each run.
    names.sort()
    message = list(names)
    locations = list(names)
    for name in dict.fromkeys(names):
        for path, detail in logs.get(name, ()):
            message.append(detail)
            if path is not None:
                locations.append(path)
    return ParsedFailure("go", "test failure", "\n".join(message), locations)
