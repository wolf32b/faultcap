"""Compare a capsule's conditions with this machine and explain what differs."""

from __future__ import annotations

import os
import re
from collections.abc import Iterator
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path, PurePosixPath

from faultcap.adapters import ADAPTERS
from faultcap.adapters.base import Collected, Target
from faultcap.collectors.environment import RELEVANT
from faultcap.collectors.git import collect_git, has_commit
from faultcap.collectors.project import digest_files
from faultcap.collectors.system import collect_os
from faultcap.collectors.tools import find_tool
from faultcap.core.capture import runtime_label
from faultcap.core.session import Session
from faultcap.privacy.paths import USER
from faultcap.privacy.redactor import has_placeholder
from faultcap.schema import OsInfo, Report


class Level(StrEnum):
    MATCH = "match"
    MINOR = "minor"
    UNKNOWN = "unknown"
    MAJOR = "major"
    BLOCKER = "blocker"


class Verdict(StrEnum):
    COMPATIBLE = "compatible"
    UNCERTAIN = "uncertain"
    BLOCKED = "blocked"


VERDICT_TEXT = {
    Verdict.COMPATIBLE: "This machine meets the captured conditions.",
    Verdict.UNCERTAIN: "You can try, but these differences may change the result.",
    Verdict.BLOCKED: "The failure cannot be reproduced here until the blockers are resolved.",
}


@dataclass(frozen=True)
class Check:
    name: str
    level: Level
    captured: str
    here: str
    explanation: str = ""


@dataclass(frozen=True)
class Assessment:
    checks: list[Check]

    @property
    def verdict(self) -> Verdict:
        levels = {item.level for item in self.checks}
        if Level.BLOCKER in levels:
            return Verdict.BLOCKED
        return Verdict.UNCERTAIN if Level.MAJOR in levels else Verdict.COMPATIBLE


def resolve_working_directory(project: Path, relative: str) -> Path | None:
    """Resolve a capsule's working directory, refusing to leave the project."""
    parts = PurePosixPath(relative.replace("\\", "/"))
    if parts.is_absolute() or ".." in parts.parts or ":" in relative:
        return None
    path = (project / parts).resolve()
    return path if path.is_dir() and path.is_relative_to(project.resolve()) else None


def _numbers(version: str) -> list[int]:
    return [int(part) for part in re.findall(r"\d+", version.split("+")[0])[:4]]


def breaking(left: str, right: str, parts: int = 1) -> bool:
    """Whether two versions differ where incompatible changes are expected."""
    first, second = _numbers(left), _numbers(right)
    if parts == 1 and first[:1] == second[:1] == [0]:
        parts = 2  # before 1.0, the second number carries breaking changes
    return first[:parts] != second[:parts]


def _check_project(report: Report, session: Session) -> Iterator[Check]:
    if not report.files:
        return
    here = {item.path: item.sha256 for item in digest_files(session.project, _names(report))}
    if not here:
        expected = ", ".join(sorted(_names(report))[:4])
        yield Check(
            "Project",
            Level.BLOCKER,
            expected,
            "none of these files",
            "This does not look like the same project. Run the command from a checkout of it.",
        )
        return
    changed = [item.path for item in report.files if here.get(item.path) != item.sha256]
    if changed:
        yield Check(
            "Manifests",
            Level.MINOR,
            f"{len(report.files)} file(s)",
            f"{len(changed)} differ",
            f"Different content: {', '.join(changed[:5])}. Declared dependencies may not match.",
        )
    else:
        yield Check("Manifests", Level.MATCH, f"{len(report.files)} file(s)", "identical")


def _names(report: Report) -> list[str]:
    """Manifest names from a capsule, limited to names that adapters know about."""
    known = re.compile(r"^[\w.][\w.\-]*$")
    return [item.path for item in report.files if known.match(item.path) and item.path != ".."]


def _check_git(report: Report, session: Session) -> Iterator[Check]:
    captured = report.git
    if captured is None:
        yield Check(
            "Source code",
            Level.UNKNOWN,
            "not recorded",
            "",
            "Nothing identifies the source version. Ask for a report made with --git.",
        )
        return
    short = captured.commit[:12]
    here = collect_git(session.project)
    if here is None:
        yield Check(
            "Commit", Level.UNKNOWN, short, "no Git repository", "The source cannot be compared."
        )
        return
    if here.commit != captured.commit:
        known = has_commit(session.project, captured.commit)
        yield Check(
            "Commit",
            Level.MAJOR,
            short,
            here.commit[:12],
            f"Different source code. Run: git checkout {short}"
            if known
            else "That commit is not in this repository. Fetch it, or ask where it was pushed.",
        )
    else:
        yield Check("Commit", Level.MATCH, short, short)
    if captured.dirty:
        yield Check(
            "Uncommitted changes",
            Level.MAJOR,
            f"{captured.modified_files} file(s)",
            f"{here.modified_files} file(s)",
            "The report came from code with local edits. Capsules never contain source code, "
            "so ask the reporter for them.",
        )
    elif here.dirty:
        yield Check(
            "Uncommitted changes",
            Level.MAJOR,
            "none",
            f"{here.modified_files} file(s)",
            "Your local edits may hide or change the failure.",
        )


def check_os(captured: OsInfo, here: OsInfo) -> Iterator[Check]:
    if captured.family != here.family:
        yield Check(
            "Operating system",
            Level.MAJOR,
            captured.name,
            here.name,
            "Paths, processes and native packages behave differently between these systems.",
        )
    elif (captured.name, captured.version) != (here.name, here.version):
        left, right = captured.name, here.name
        if left == right:
            left, right = captured.version, here.version
        yield Check("Operating system", Level.MINOR, left, right)
    else:
        yield Check("Operating system", Level.MATCH, captured.name, here.name)
    if captured.architecture != here.architecture:
        yield Check(
            "Architecture",
            Level.MAJOR,
            captured.architecture,
            here.architecture,
            "Native extensions and numeric edge cases can differ.",
        )
    else:
        yield Check("Architecture", Level.MATCH, captured.architecture, here.architecture)
    if captured.libc and here.libc and captured.libc.split()[0] != here.libc.split()[0]:
        yield Check(
            "C library",
            Level.MAJOR,
            captured.libc,
            here.libc,
            "Binary packages are built separately for each C library.",
        )
    if captured.container != here.container:
        yield Check(
            "Container",
            Level.MINOR,
            "yes" if captured.container else "no",
            "yes" if here.container else "no",
        )


def _check_command(report: Report, session: Session) -> Iterator[Check]:
    command = report.command
    if command is None:
        return
    unknown = sum(has_placeholder(item) or USER in item for item in command.argv)
    if unknown:
        yield Check(
            "Arguments",
            Level.BLOCKER,
            f"{unknown} redacted",
            "",
            "Secret or personal values were removed. Supply the full command yourself: "
            "faultcap replay REPORT -- COMMAND",
        )
    program = session.paths.expand(command.argv[0])
    cwd = resolve_working_directory(session.project, command.working_directory)
    if cwd is None:
        yield Check(
            "Working directory",
            Level.BLOCKER,
            command.working_directory,
            "missing",
            "The command ran in a directory that does not exist here.",
        )
        return
    if Path(program).name == program:
        found = find_tool(program) is not None
    else:
        path = _inside(session.project, cwd, program)
        if path is None:
            # Even looking at a path such as \\\\server\\share would contact that server.
            yield Check(
                "Program",
                Level.UNKNOWN,
                command.argv[0],
                "not checked",
                "It is outside this project, and a report's paths are not trusted.",
            )
            return
        found = any(path.with_name(path.name + suffix).is_file() for suffix in ("", ".exe", ".cmd"))
    if found:
        yield Check("Program", Level.MATCH, command.argv[0], "found")
    else:
        yield Check(
            "Program", Level.BLOCKER, command.argv[0], "not found", "Install it or add it to PATH."
        )


def _inside(project: Path, cwd: Path, program: str) -> Path | None:
    """Join a path from a report by text alone, and only if it stays in the project."""
    root = os.path.normpath(project)
    path = os.path.normpath(os.path.join(cwd, program))  # noqa: PTH118 - no file access
    if not os.path.normcase(path).startswith(os.path.normcase(root) + os.sep):
        return None
    return Path(path)


def _collect_here(report: Report, session: Session) -> Collected:
    argv = report.command.argv if report.command else []
    target = Target(session.project, argv, "all", trusted=False)
    merged = Collected()
    for adapter in ADAPTERS:
        if adapter.name in report.ecosystems:
            found = adapter.collect(target)
            merged.runtimes += found.runtimes
            merged.dependencies += found.dependencies
    return merged


def _check_runtimes(report: Report, local: Collected) -> Iterator[Check]:
    here = {item.name: item for item in local.runtimes}
    for captured in report.runtimes:
        if captured.version is None:
            continue
        label = runtime_label(captured.name)
        found = here.get(captured.name)
        if found is None or found.version is None:
            optional = captured.name == "docker"
            yield Check(
                label,
                Level.MINOR if optional else Level.BLOCKER,
                captured.version,
                "not found",
                "" if optional else f"Install {label} {captured.version}.",
            )
            continue
        level = Level.MATCH
        explanation = ""
        if captured.version != found.version:
            level = Level.MINOR
            parts = 2 if captured.name == "python" else 1
            if captured.name in {"python", "node"} and breaking(
                captured.version, found.version, parts
            ):
                level = Level.MAJOR
                explanation = "Behaviour and compatible packages change between these releases."
        elif captured.detail != found.detail and captured.detail and found.detail:
            level = Level.MAJOR
            explanation = f"Captured on {captured.detail}, but this is {found.detail}."
        yield Check(label, level, captured.version, found.version, explanation)


def packages_in_failure(report: Report) -> set[str]:
    """Names of packages in the captured stack: ``rich/console.py`` or ``@a/b/x.js``."""
    found = set()
    for location in report.fingerprint.location if report.fingerprint else []:
        parts = location[:600].lower().split("/")
        found.add("/".join(parts[:2]) if parts[0].startswith("@") else parts[0])
    return found


def _check_dependencies(report: Report, local: Collected) -> Iterator[Check]:
    here = {(item.ecosystem, item.name): item.version for item in local.dependencies}
    captured = [item for item in report.dependencies if item.version is not None]
    in_failure = packages_in_failure(report)
    minor: list[str] = []
    missing_indirect: list[str] = []
    matched = 0
    for item in captured:
        version = item.version or ""
        found = here.get((item.ecosystem, item.name))
        involved = bool({item.name.lower(), item.name.lower().replace("-", "_")} & in_failure)
        if found == version:
            matched += 1
        elif found is None and (item.direct or involved):
            yield Check(
                item.name,
                Level.BLOCKER,
                version,
                "not installed",
                "It appears in the captured stack. Install it first."
                if involved
                else "The project depends on it. Install the project's dependencies first.",
            )
        elif found is None:
            missing_indirect.append(item.name)
        elif involved or (item.direct and breaking(version, found)):
            yield Check(
                item.name,
                Level.MAJOR,
                version,
                found,
                "It appears in the captured stack, so its version matters."
                if involved
                else "These releases may be incompatible.",
            )
        else:
            minor.append(f"{item.name} {version} -> {found}")
    if minor:
        more = f" and {len(minor) - 5} more" if len(minor) > 5 else ""
        yield Check(
            "Other packages",
            Level.MINOR,
            f"{len(minor)} version(s)",
            "different",
            ", ".join(minor[:5]) + more,
        )
    if missing_indirect:
        yield Check(
            "Indirect packages",
            Level.MINOR,
            f"{len(missing_indirect)} package(s)",
            "not installed",
            ", ".join(missing_indirect[:8]),
        )
    if matched:
        yield Check("Packages", Level.MATCH, f"{matched} package(s)", "same version")


def _check_environment(report: Report) -> Iterator[Check]:
    for item in report.environment:
        configured = item.name not in RELEVANT
        present = item.name in os.environ
        level = Level.MAJOR if configured else Level.MINOR
        if item.name == "VIRTUAL_ENV":
            continue
        if item.present != present:
            yield Check(
                item.name,
                level,
                "set" if item.present else "not set",
                "set" if present else "not set",
                "The project lists this variable as relevant." if configured else "",
            )
        elif (
            item.value is not None
            and not has_placeholder(item.value)
            and os.environ[item.name] != item.value
        ):
            # The local value stays off the screen; it could be sensitive.
            yield Check(item.name, level, item.value, "a different value")
        elif configured:
            yield Check(item.name, Level.MATCH, "set" if present else "not set", "same")


def assess(report: Report, session: Session) -> Assessment:
    """Check every captured condition against this machine. Runs no capsule content."""
    checks = [
        *_check_project(report, session),
        *_check_git(report, session),
        *check_os(report.os, collect_os()),
    ]
    checks += _check_command(report, session)
    local = _collect_here(report, session)
    checks += _check_runtimes(report, local)
    # Without the project, every package would be reported as missing.
    if not any(item.name == "Project" for item in checks):
        checks += _check_dependencies(report, local)
    checks += _check_environment(report)
    return Assessment(checks)
