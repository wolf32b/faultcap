"""Exercise Go failure fingerprinting through the real capture command."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from faultcap.capsule.archive import read_capsule
from faultcap.core.fingerprint import Outcome, compare


def test_cli_captures_stable_go_panic(tmp_path: Path) -> None:
    fingerprints = []
    # A stand-in emits the shape of go run's actual stderr without a Go
    # dependency or any project/network operations.
    for index, (goroutine, state) in enumerate(
        (("1", "running"), ("47", "running, locked to thread"))
    ):
        project = tmp_path / f"checkout-{index}"
        project.mkdir()
        (project / ".git").mkdir()
        script = project / "failure_output.py"
        output = (
            "panic: item unavailable\n\n"
            f"goroutine {goroutine} [{state}]:\n"
            f"main.load(0xc0000{index}123)\n"
            f"\t{project / 'cart.go'}:{12 + index} +0x4a\n"
        )
        script.write_text(
            f"import sys\nsys.stderr.write({output!r})\nraise SystemExit(2)\n", encoding="utf-8"
        )
        result = subprocess.run(
            [
                sys.executable,
                "-m",
                "faultcap",
                "run",
                "-o",
                f"result-{index}",
                "--",
                sys.executable,
                str(script),
            ],
            cwd=project,
            capture_output=True,
            timeout=60,
            check=False,
        )
        assert result.returncode == 2, result.stderr
        report = read_capsule(project / f"result-{index}.fcap").report
        assert report.fingerprint is not None
        assert report.fingerprint.kind == "go"
        assert report.fingerprint.location == ["cart.go:main.load"]
        fingerprints.append(report.fingerprint)
    assert compare(*fingerprints)[0] == Outcome.REPRODUCED
