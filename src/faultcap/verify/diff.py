"""Compare the conditions of two reports with each other.

Unlike ``compat``, neither side is this machine, so nothing local is read and
nothing can be a blocker. A condition that only one report recorded is unknown,
not different: the other report may simply have been made with other settings.
"""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass

from faultcap.collectors.environment import RELEVANT
from faultcap.core.capture import format_command, runtime_label
from faultcap.core.fingerprint import Outcome, compare
from faultcap.privacy.redactor import has_placeholder
from faultcap.schema import Dependency, Report
from faultcap.verify.compat import Check, Level, breaking, check_os, packages_in_failure

NOT_LISTED = "not listed"


@dataclass(frozen=True)
class Difference:
    checks: list[Check]
    failure: str
    same_failure: bool | None
    """None when at least one report contains no failure."""


def _check_command(first: Report, second: Report) -> Iterator[Check]:
    if first.command is None or second.command is None:
        return
    left, right = format_command(first.command.argv), format_command(second.command.argv)
    if left == right:
        yield Check("Command", Level.MATCH, left, right)
    elif _portable(first.command.argv) == _portable(second.command.argv):
        yield Check("Command", Level.MINOR, left, right)
    else:
        yield Check(
            "Command", Level.MAJOR, left, right, "The reports come from different commands."
        )
    places = first.command.working_directory, second.command.working_directory
    if places[0] != places[1]:
        yield Check("Working directory", Level.MINOR, *places)


def _portable(argv: list[str]) -> list[str]:
    """The same command without the place where its program is installed."""
    program = argv[0].replace("\\", "/").rsplit("/", 1)[-1]
    return [program.lower().removesuffix(".exe"), *argv[1:]]


def _check_git(first: Report, second: Report) -> Iterator[Check]:
    left, right = first.git, second.git
    if left is None or right is None:
        yield Check(
            "Source code",
            Level.UNKNOWN,
            left.commit[:12] if left else "not recorded",
            right.commit[:12] if right else "not recorded",
            "The source versions cannot be compared. Make both reports with --git.",
        )
        return
    level = Level.MATCH if left.commit == right.commit else Level.MAJOR
    yield Check(
        "Commit",
        level,
        left.commit[:12],
        right.commit[:12],
        "" if level is Level.MATCH else "Different source code.",
    )
    if left.dirty or right.dirty:
        yield Check(
            "Uncommitted changes",
            Level.MAJOR,
            f"{left.modified_files} file(s)",
            f"{right.modified_files} file(s)",
            "Reports never contain source code, so local edits cannot be compared.",
        )


def _check_files(first: Report, second: Report) -> Iterator[Check]:
    left = {item.path: item.sha256 for item in first.files}
    right = {item.path: item.sha256 for item in second.files}
    if not left or not right:
        return
    changed = sorted(
        path for path in left.keys() | right.keys() if left.get(path) != right.get(path)
    )
    counts = f"{len(left)} file(s)", f"{len(right)} file(s)"
    if not changed:
        yield Check("Manifests", Level.MATCH, *counts)
        return
    more = f" and {len(changed) - 5} more" if len(changed) > 5 else ""
    yield Check(
        "Manifests", Level.MINOR, *counts, f"Different content: {', '.join(changed[:5])}{more}."
    )


def _check_runtimes(first: Report, second: Report) -> Iterator[Check]:
    left = {item.name: item for item in first.runtimes}
    right = {item.name: item for item in second.runtimes}
    for name in [*left, *(name for name in right if name not in left)]:
        label = runtime_label(name)
        one, other = left.get(name), right.get(name)
        if one is None or other is None:
            yield Check(
                label,
                Level.UNKNOWN,
                (one.version or "not found") if one else NOT_LISTED,
                (other.version or "not found") if other else NOT_LISTED,
                "Only one report looked for it.",
            )
            continue
        versions = one.version or "not found", other.version or "not found"
        level, explanation = Level.MATCH, ""
        if one.version is None or other.version is None:
            if one.version == other.version:
                continue
            level = Level.MINOR if name == "docker" else Level.MAJOR
            explanation = "It is missing on one side."
        elif one.version != other.version:
            level = Level.MINOR
            parts = 2 if name == "python" else 1
            if name in {"python", "node"} and breaking(one.version, other.version, parts):
                level = Level.MAJOR
                explanation = "Behaviour and compatible packages change between these releases."
        elif one.detail and other.detail and one.detail != other.detail:
            level = Level.MAJOR
            versions = one.detail, other.detail
            explanation = "The version is the same, but the implementation is not."
        yield Check(label, level, *versions, explanation)


def _check_dependencies(first: Report, second: Report) -> Iterator[Check]:
    left = {(item.ecosystem, item.name): item for item in first.dependencies}
    right = {(item.ecosystem, item.name): item for item in second.dependencies}
    if not left or not right:
        return
    in_failure = packages_in_failure(first) | packages_in_failure(second)
    matched = 0
    minor: list[str] = []
    unlisted: list[str] = []
    for key in sorted(left.keys() | right.keys()):
        one, other = left.get(key), right.get(key)
        name = key[1]
        involved = bool({name.lower(), name.lower().replace("-", "_")} & in_failure)
        if one is None or other is None:
            if involved:
                yield Check(
                    name,
                    Level.UNKNOWN,
                    _version(one),
                    _version(other),
                    "It appears in a captured stack, but only one report lists it.",
                )
            else:
                unlisted.append(name)
        elif one.version == other.version:
            matched += one.version is not None
        elif one.version is None or other.version is None:
            yield Check(
                name, Level.MAJOR, _version(one), _version(other), "It is missing on one side."
            )
        elif involved or ((one.direct or other.direct) and breaking(one.version, other.version)):
            yield Check(
                name,
                Level.MAJOR,
                one.version,
                other.version,
                "It appears in a captured stack, so its version matters."
                if involved
                else "These releases may be incompatible.",
            )
        else:
            minor.append(f"{name} {one.version} / {other.version}")
    yield from _grouped("Other packages", minor, "different version")
    yield from _grouped("Packages in one report", unlisted, "listed once")
    if matched:
        yield Check("Packages", Level.MATCH, f"{matched} package(s)", "same version")


def _version(item: Dependency | None) -> str:
    return NOT_LISTED if item is None else item.version or "not installed"


def _grouped(name: str, items: list[str], what: str) -> Iterator[Check]:
    if items:
        more = f" and {len(items) - 5} more" if len(items) > 5 else ""
        yield Check(
            name, Level.MINOR, f"{len(items)} package(s)", what, ", ".join(items[:5]) + more
        )


def _check_environment(first: Report, second: Report) -> Iterator[Check]:
    left = {item.name: item for item in first.environment}
    right = {item.name: item for item in second.environment}
    for name in sorted((left.keys() | right.keys()) - {"VIRTUAL_ENV"}):
        one, other = left.get(name), right.get(name)
        configured = name not in RELEVANT
        if configured and (one is None or other is None):
            # Configured names are recorded even when unset, so absence means other settings.
            yield Check(
                name,
                Level.UNKNOWN,
                _state(one.present if one else None),
                _state(other.present if other else None),
                "Only one project configuration lists this variable.",
            )
            continue
        # Built-in names are recorded only when they are set.
        states = one is not None and one.present, other is not None and other.present
        level = Level.MAJOR if configured else Level.MINOR
        if states[0] != states[1]:
            yield Check(
                name,
                level,
                _state(states[0]),
                _state(states[1]),
                "The project lists this variable as relevant." if configured else "",
            )
        elif (
            one
            and other
            and one.value is not None
            and other.value is not None
            and one.value != other.value
            and not (has_placeholder(one.value) or has_placeholder(other.value))
        ):
            yield Check(name, level, one.value or "empty", other.value or "empty")
        elif configured:
            yield Check(name, Level.MATCH, _state(states[0]), _state(states[1]))


def _state(present: bool | None) -> str:
    return "not recorded" if present is None else "set" if present else "not set"


def _compare_failures(first: Report, second: Report) -> tuple[bool | None, str]:
    left, right = first.fingerprint, second.fingerprint
    if left is None or right is None:
        if left is None and right is None:
            return None, "Neither report contains a failure."
        return None, f"Only the {'second' if left is None else 'first'} report contains a failure."
    if right.exit_code is None:
        left, right = right, left  # A log has no exit code, which only the first side may lack.
    outcome, explanation = compare(left, right)
    if outcome is Outcome.REPRODUCED:
        return True, "Both reports show the same failure."
    if outcome is Outcome.SIMILAR:
        return False, explanation
    return False, "The reports show different failures."


def diff(first: Report, second: Report) -> Difference:
    """Compare everything both reports recorded. Reads nothing from this machine."""
    same, failure = _compare_failures(first, second)
    checks = [
        *_check_command(first, second),
        *_check_git(first, second),
        *_check_files(first, second),
        *check_os(first.os, second.os),
        *_check_runtimes(first, second),
        *_check_dependencies(first, second),
        *_check_environment(first, second),
    ]
    return Difference(checks, failure, same)
