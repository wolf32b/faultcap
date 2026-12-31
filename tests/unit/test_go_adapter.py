"""Go panic and test diagnostics, without requiring an installed Go toolchain."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path
from unittest.mock import Mock

import pytest

from faultcap.adapters import go
from faultcap.adapters.base import Target
from faultcap.adapters.go import GoAdapter
from faultcap.collectors.project import find_project
from faultcap.core.fingerprint import Outcome, compare, fingerprint

_PANIC = """\
panic: item unavailable

goroutine 1 [running]:
main.(*cart).load(0xc00001e080)
    <project>/cart.go:8 +0x51
main.main()
    <project>/main.go:12 +0x90

goroutine 18 [chan receive]:
main.worker()
    <project>/worker.go:25 +0x22
created by main.main in goroutine 1
    <project>/main.go:10 +0x52
"""

_TEST = """\
--- FAIL: TestCart (0.01s)
    --- FAIL: TestCart/empty (0.00s)
        cart_test.go:19: got 4, want 3
FAIL
FAIL\texample.com/cart\t0.013s
FAIL
"""


def test_go_panic_matches_across_addresses_goroutines_and_line_changes() -> None:
    expected = fingerprint("", _PANIC, 2)
    other = (
        _PANIC.replace("goroutine 1 ", "goroutine 42 ")
        .replace("goroutine 18", "goroutine 71")
        .replace("0xc00001e080", "0xc000022040")
        .replace(":8 +0x51", ":18 +0x99")
        .replace("worker.go:25", "other.go:50")
    )
    actual = fingerprint("", other, 2)
    assert (expected.kind, expected.error_type, expected.message) == (
        "go",
        "panic",
        "item unavailable",
    )
    assert expected.location == ["cart.go:main.(*cart).load", "main.go:main.main"]
    assert compare(expected, actual)[0] == Outcome.REPRODUCED
    changed = fingerprint("", other.replace("item unavailable", "wrong item"), 2)
    assert compare(expected, changed)[0] == Outcome.SIMILAR
    moved = fingerprint("", other.replace("main.(*cart).load", "main.(*cart).save"), 2)
    assert compare(expected, moved)[0] == Outcome.SIMILAR


def test_go_panic_accepts_running_goroutine_locked_to_thread() -> None:
    expected = fingerprint("", _PANIC, 2)
    locked = fingerprint("", _PANIC.replace("[running]", "[running, locked to thread]"), 2)
    assert locked.kind == "go"
    assert locked.location == expected.location
    assert compare(expected, locked)[0] == Outcome.REPRODUCED


def test_go_test_failures_preserve_subtest_names_and_diagnostic_values() -> None:
    expected = fingerprint(_TEST, "", 1)
    other = _TEST.replace("0.01s", "0.10s").replace("0.013s", "0.12s").replace(":19:", ":31:")
    actual = fingerprint(other, "", 1)
    assert (expected.kind, expected.error_type) == ("go", "test failure")
    assert expected.location == ["TestCart", "TestCart/empty", "cart_test.go"]
    assert "got 4, want 3" in expected.message
    assert compare(expected, actual)[0] == Outcome.REPRODUCED
    assert (
        compare(expected, fingerprint(other.replace("got 4", "got 5"), "", 1))[0] == Outcome.SIMILAR
    )
    assert (
        compare(expected, fingerprint(other.replace("/empty", "/full"), "", 1))[0]
        == Outcome.SIMILAR
    )


def test_go_parser_does_not_recognise_an_ordinary_panic_message() -> None:
    assert fingerprint("", "panic: example in a log without a stack", 1).kind == "generic"


_VERBOSE = """
=== RUN   TestCart
=== RUN   TestCart/empty
    cart_test.go:19: got 4, want 3
        additional comparison
=== RUN   TestCart/full
    cart_test.go:28: successful log ignored
--- FAIL: TestCart (0.00s)
    --- FAIL: TestCart/empty (0.00s)
    --- PASS: TestCart/full (0.00s)
FAIL
FAIL    example.com/cart    0.003s
"""


def test_verbose_go_failures_keep_only_failed_diagnostics() -> None:
    report = fingerprint(_VERBOSE, "", 1)
    assert report.kind == "go"
    assert "got 4, want 3" in report.message
    assert "additional comparison" in report.message
    assert "successful log ignored" not in report.message
    assert (
        compare(report, fingerprint(_VERBOSE.replace("got 4", "got 5"), "", 1))[0]
        == Outcome.SIMILAR
    )
    assert (
        compare(
            report, fingerprint(_VERBOSE.replace("successful log ignored", "another pass"), "", 1)
        )[0]
        == Outcome.REPRODUCED
    )


def test_parallel_go_failures_are_stable_across_completion_orders() -> None:
    start = """\
=== RUN   TestCart
=== RUN   TestCart/empty
=== PAUSE TestCart/empty
=== RUN   TestCart/full
=== PAUSE TestCart/full
=== CONT  TestCart/empty
=== CONT  TestCart/full
=== NAME  TestCart/empty
    cart_test.go:19: got 4, want 3
        additional empty comparison
=== NAME  TestCart/full
    stock_test.go:28: got 6, want 5
"""
    summary = "--- FAIL: TestCart (0.00s)\n"
    empty = "    --- FAIL: TestCart/empty (0.00s)\n"
    full = "    --- FAIL: TestCart/full (0.00s)\n"
    finish = "FAIL\nFAIL    example.com/cart    0.003s\n"
    first = start + summary + empty + full + finish
    second = start + summary + full + empty + finish
    expected = fingerprint(first, "", 1)
    actual = fingerprint(second, "", 1)
    assert expected.kind == "go"
    assert expected.location == [
        "TestCart",
        "TestCart/empty",
        "TestCart/full",
        "cart_test.go",
        "stock_test.go",
    ]
    assert "got 4, want 3\nadditional empty comparison\nstock_test.go: got 6, want 5" in (
        expected.message
    )
    assert expected.digest == actual.digest
    assert compare(expected, actual)[0] == Outcome.REPRODUCED
    changed = fingerprint(second.replace("got 6", "got 7"), "", 1)
    assert compare(expected, changed)[0] == Outcome.SIMILAR


def test_go_parser_handles_long_whitespace_without_quadratic_backtracking() -> None:
    # Use a process timeout so a regression cannot hang the suite. The 250 KB
    # line is within the default retained output limit.
    subprocess.run(
        [
            sys.executable,
            "-c",
            (
                "from faultcap.adapters.go import GoAdapter; "
                "parser = GoAdapter(); "
                "spaces = ' ' * 250_000; "
                "test = parser.parse_failure('--- FAIL: TestA (0.00s)\\n' + spaces, ''); "
                "assert test is not None and test.message == 'TestA'; "
                "assert parser.parse_failure('', "
                "'panic: failure\\ngoroutine 1 [running]:\\nmain.main()\\n' + spaces) is None"
            ),
        ],
        check=True,
        timeout=10,
    )


def test_same_name_failures_across_packages_do_not_duplicate_diagnostics() -> None:
    output = """\
=== RUN   TestA
    a_test.go:10: first package
--- FAIL: TestA (0.00s)
FAIL
FAIL    example.com/a    0.003s
=== RUN   TestA
    b_test.go:20: second package
--- FAIL: TestA (0.00s)
FAIL
FAIL    example.com/b    0.003s
"""
    result = GoAdapter().parse_failure(output, "")
    assert result is not None
    assert result.message == "TestA\nTestA\na_test.go: first package\nb_test.go: second package"
    assert result.location == ["TestA", "TestA", "a_test.go", "b_test.go"]


def test_go_collect_uses_local_version_and_manifest_names_only(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    executable = tmp_path / "bin" / "go"
    probe = Mock(return_value="go version go1.25.5 linux/amd64")
    monkeypatch.setattr(go, "find_tool", lambda name: executable if name == "go" else None)
    monkeypatch.setattr(go, "query", probe)
    (tmp_path / "go.mod").write_text("module example.com/cart", encoding="utf-8")
    (tmp_path / "go.sum").touch()
    adapter = GoAdapter()
    assert adapter.detect(Target(tmp_path))
    captured = adapter.collect(Target(tmp_path, ["/untrusted/project/go", "test"], trusted=False))
    assert captured.manifests == ["go.mod", "go.sum"]
    assert [(item.name, item.version) for item in captured.runtimes] == [("go", "1.25.5")]
    assert captured.dependencies == []
    probe.assert_called_once_with([executable, "version"], environment={"GOTOOLCHAIN": "local"})


def test_go_detection_and_missing_runtime(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    adapter = GoAdapter()
    monkeypatch.setattr(go, "find_tool", lambda _: None)
    assert not adapter.detect(Target(tmp_path, ["python", "x.py"]))
    assert adapter.detect(Target(tmp_path, ["go.exe", "test"]))
    result = adapter.collect(Target(tmp_path, ["go", "test"]))
    assert [(item.name, item.version) for item in result.runtimes] == [("go", None)]


def test_go_module_is_discovered_from_a_nested_directory(tmp_path: Path) -> None:
    project = tmp_path / "module"
    child = project / "cmd" / "cart"
    child.mkdir(parents=True)
    (project / "go.mod").write_text("module example.com/cart", encoding="utf-8")
    assert find_project(child) == project
