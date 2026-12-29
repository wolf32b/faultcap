"""Install a built wheel in a clean environment and use it as a user would."""

from __future__ import annotations

import os
import re
import subprocess
import sys
import tempfile
import venv
import zipfile
from pathlib import Path


def check_pypi_page(wheel: Path) -> None:
    """Links relative to the repository are broken on PyPI."""
    with zipfile.ZipFile(wheel) as archive:
        [metadata] = [n for n in archive.namelist() if n.endswith(".dist-info/METADATA")]
        page = archive.read(metadata).decode("utf-8")
    links = re.findall(r'(?:\]\(|(?:src|href)=")([^)"]+)', page)
    if not links:
        sys.exit("The package has no description")
    if broken := [link for link in links if not link.startswith(("https://", "#"))]:
        sys.exit(f"These links do not work on PyPI: {', '.join(broken)}")


def main() -> None:
    [wheel] = Path(sys.argv[1]).resolve().glob("*.whl")
    check_pypi_page(wheel)
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as folder:
        root = Path(folder)
        venv.create(root / "env", with_pip=True)
        scripts = root / "env" / ("Scripts" if os.name == "nt" else "bin")
        python = scripts / ("python.exe" if os.name == "nt" else "python")
        faultcap = scripts / ("faultcap.exe" if os.name == "nt" else "faultcap")
        subprocess.run([python, "-m", "pip", "install", "-q", wheel], check=True)
        project = root / "project"
        project.mkdir()

        def run(*arguments: str | Path, expect: int = 0) -> None:
            print("$ faultcap", *arguments, flush=True)
            code = subprocess.run([faultcap, *arguments], cwd=project, check=False).returncode
            if code != expect:
                sys.exit(f"Expected exit code {expect}, got {code}")

        run("--version")
        run("doctor")
        run("run", "-o", "a", "--", python, "-c", "raise ValueError('smoke')", expect=1)
        run("inspect", "a.fcap")
        run("verify", "a.fcap")
        run("replay", "--yes", "a.fcap")
        run("export", "a.fcap")
    print("The wheel works.")


if __name__ == "__main__":
    main()
