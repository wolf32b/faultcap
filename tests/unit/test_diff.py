from __future__ import annotations

import os
from pathlib import Path

import pytest

from faultcap.core.fingerprint import fingerprint
from faultcap.schema import Dependency, EnvVar, FileDigest, GitInfo, OsInfo, Report, Runtime
from faultcap.verify.compat import Check, Level
from faultcap.verify.diff import diff
from tests.factories import make_report


def checks(first: Report, second: Report) -> dict[str, Check]:
    """Compare both ways, because the order must never change a level."""
    found = {item.name: item for item in diff(first, second).checks}
    swapped = {item.name: item.level for item in diff(second, first).checks}
    assert {name: item.level for name, item in found.items()} == swapped
    return found


def package(name: str, version: str | None, *, direct: bool = True) -> Dependency:
    return Dependency(ecosystem="python", name=name, version=version, direct=direct)


def command(*argv: str, cwd: str = ".") -> dict[str, object]:
    original = make_report().command
    assert original is not None
    return {"command": original.model_copy(update={"argv": list(argv), "working_directory": cwd})}


def test_identical_reports_match() -> None:
    report = make_report(
        git=GitInfo(commit="a" * 40),
        files=[FileDigest(path="pyproject.toml", sha256="0" * 64)],
        runtimes=[Runtime(name="python", version="3.12.1", detail="CPython")],
        dependencies=[package("rich", "13.0.0")],
        environment=[EnvVar(name="MODE", present=True)],
    )
    found = diff(report, report)
    assert {item.level for item in found.checks} == {Level.MATCH}
    assert found.same_failure is True


def test_never_looks_at_this_machine(monkeypatch: pytest.MonkeyPatch) -> None:
    def fail(*_: object, **__: object) -> None:
        raise AssertionError("touched the local machine")

    for name in ("exists", "is_file", "stat", "open", "resolve"):
        monkeypatch.setattr(Path, name, fail)
    monkeypatch.setattr(os, "environ", {})
    diff(make_report(**command(r"\\server\share\x.exe")), make_report(**command("/bin/x")))


@pytest.mark.parametrize(
    ("argv", "level"),
    [
        (["python", "app.py"], Level.MATCH),
        (["/usr/bin/python", "app.py"], Level.MINOR),
        ([r"C:\Python\Python.exe", "app.py"], Level.MINOR),
        (["python", "other.py"], Level.MAJOR),
    ],
)
def test_command(argv: list[str], level: Level) -> None:
    assert checks(make_report(), make_report(**command(*argv)))["Command"].level is level


def test_working_directory() -> None:
    found = checks(make_report(), make_report(**command("python", "app.py", cwd="sub")))
    assert found["Working directory"].level is Level.MINOR


def test_git() -> None:
    plain, one = make_report(), make_report(git=GitInfo(commit="a" * 40))
    other = make_report(git=GitInfo(commit="b" * 40))
    dirty = make_report(git=GitInfo(commit="a" * 40, modified_files=1))
    assert checks(plain, one)["Source code"].level is Level.UNKNOWN
    assert checks(one, other)["Commit"].level is Level.MAJOR
    assert checks(one, dirty)["Uncommitted changes"].level is Level.MAJOR


def test_manifests() -> None:
    first = make_report(files=[FileDigest(path="a", sha256="0" * 64)])
    second = make_report(
        files=[FileDigest(path="a", sha256="0" * 64), FileDigest(path="b", sha256="1" * 64)]
    )
    assert checks(first, second)["Manifests"].explanation == "Different content: b."
    assert "Manifests" not in checks(first, make_report())


def test_operating_system() -> None:
    windows = OsInfo(family="windows", name="Windows 11", version="10.0", architecture="arm64")
    found = checks(make_report(), make_report(os=windows))
    assert found["Operating system"].level is Level.MAJOR
    assert found["Architecture"].level is Level.MAJOR


@pytest.mark.parametrize(
    ("name", "left", "right", "level"),
    [
        ("python", "3.12.1", "3.12.9", Level.MINOR),
        ("python", "3.12.1", "3.13.0", Level.MAJOR),
        ("python", "3.12.1", None, Level.MAJOR),
        ("docker", "27.0", None, Level.MINOR),
    ],
)
def test_runtimes(name: str, left: str, right: str | None, level: Level) -> None:
    reports = [make_report(runtimes=[Runtime(name=name, version=item)]) for item in (left, right)]
    (found,) = [item for item in checks(*reports).values() if item.name.lower() == name]
    assert found.level is level


def test_runtime_in_one_report_only_is_unknown() -> None:
    report = make_report(runtimes=[Runtime(name="node", version="24.0.0")])
    assert checks(report, make_report())["Node.js"].level is Level.UNKNOWN


def test_python_implementation() -> None:
    reports = [
        make_report(runtimes=[Runtime(name="python", version="3.11.1", detail=item)])
        for item in ("CPython", "PyPy")
    ]
    assert checks(*reports)["Python"].level is Level.MAJOR


def test_packages() -> None:
    first = make_report(
        dependencies=[
            package("same", "1.0"),
            package("major", "1.0"),
            package("minor", "1.0"),
            package("indirect", "1.0", direct=False),
            package("gone", "1.0"),
            package("unlisted", "1.0"),
        ]
    )
    second = make_report(
        dependencies=[
            package("same", "1.0"),
            package("major", "2.0"),
            package("minor", "1.1"),
            package("indirect", "2.0", direct=False),
            package("gone", None),
        ]
    )
    found = checks(first, second)
    assert found["major"].level is Level.MAJOR
    assert found["gone"].level is Level.MAJOR
    assert found["Other packages"].captured == "2 package(s)"
    assert found["Packages in one report"].explanation == "unlisted"
    assert found["Packages"].captured == "1 package(s)"


def test_a_package_in_either_stack_matters_more() -> None:
    text = (
        "Traceback (most recent call last):\n"
        '  File "/x/site-packages/my_lib/core.py", line 1, in f\nValueError: x\n'
    )
    failing = make_report(
        fingerprint=fingerprint("", text, 1),
        dependencies=[package("my-lib", "1.2.0", direct=False)],
    )
    passing = make_report(fingerprint=None, dependencies=[package("my-lib", "1.2.1", direct=False)])
    assert checks(failing, passing)["my-lib"].level is Level.MAJOR
    absent = make_report(dependencies=[package("other", "1")])
    assert checks(failing, absent)["my-lib"].level is Level.UNKNOWN


def test_environment() -> None:
    first = make_report(
        environment=[
            EnvVar(name="CI", present=True),
            EnvVar(name="MODE", present=True, value="fast"),
            EnvVar(name="ONLY_FIRST", present=True),
            EnvVar(name="REGION", present=True),
            EnvVar(name="TOKEN", present=True, value="<redacted:assignment#1>"),
            EnvVar(name="VIRTUAL_ENV", present=True),
        ]
    )
    second = make_report(
        environment=[
            EnvVar(name="MODE", present=True, value="slow"),
            EnvVar(name="REGION", present=False),
            EnvVar(name="TOKEN", present=True, value="<redacted:assignment#2>"),
        ]
    )
    found = checks(first, second)
    assert found["CI"].level is Level.MINOR
    assert found["CI"].here == "not set"
    assert (found["MODE"].captured, found["MODE"].here) == ("fast", "slow")
    assert found["ONLY_FIRST"].level is Level.UNKNOWN
    assert found["REGION"].level is Level.MAJOR
    assert found["TOKEN"].level is Level.MATCH
    assert "VIRTUAL_ENV" not in found


@pytest.mark.parametrize(
    ("other", "same", "words"),
    [
        (fingerprint("", "ValueError: no", 1), True, "same failure"),
        (fingerprint("", "ValueError: no", None), True, "same failure"),
        (fingerprint("", "ValueError: no", 2), False, "exit code"),
        (fingerprint("", "Segmentation fault", 139), False, "different failures"),
        (None, None, "Only the first report"),
    ],
)
def test_failures(other: object, same: bool | None, words: str) -> None:
    first, second = make_report(), make_report(fingerprint=other)
    found = diff(first, second)
    assert found.same_failure is same
    assert words in found.failure
    assert diff(second, first).same_failure is same


def test_no_failure_at_all() -> None:
    quiet = make_report(fingerprint=None)
    assert diff(quiet, quiet).same_failure is None
