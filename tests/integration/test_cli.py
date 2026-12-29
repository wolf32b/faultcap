"""Drive the installed command the way a user would."""

from __future__ import annotations

import json
import os
import shutil
import signal
import subprocess
import sys
import time
import zipfile
from collections.abc import Callable
from pathlib import Path

import pytest
from typer.testing import CliRunner

from faultcap import __version__
from faultcap.capsule.archive import pack, read_capsule
from faultcap.cli.app import app
from faultcap.core.capture import build_capsule
from faultcap.core.session import Session
from faultcap.errors import LeakError
from faultcap.privacy.redactor import Redactor
from faultcap.schema import CommandInfo, Report, StreamInfo
from tests.factories import make_capsule

Cli = Callable[..., subprocess.CompletedProcess[str]]

BROKEN = """\
import sys

def load(value):
    return int(value)

print("starting")
load("not a number")
"""


@pytest.fixture
def cli(project: Path) -> Cli:
    def run(
        *arguments: str, stdin: str = "", env: dict[str, str] | None = None, cwd: Path | None = None
    ) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, "-m", "faultcap", *arguments],
            cwd=cwd or project,
            input=stdin,
            env={**os.environ, "PYTHONIOENCODING": "utf-8", "COLUMNS": "200", **(env or {})},
            capture_output=True,
            encoding="utf-8",
            timeout=60,
        )

    return run


@pytest.fixture
def broken(project: Path) -> Path:
    path = project / "app.py"
    path.write_text(BROKEN, encoding="utf-8")
    return path


def members(path: Path) -> str:
    with zipfile.ZipFile(path) as handle:
        return "\n".join(handle.read(name).decode() for name in handle.namelist())


def craft(path: Path, argv: list[str], working_directory: str = ".", **changes: object) -> Path:
    """Write a capsule as somebody else might have made it."""
    stream = StreamInfo(total_bytes=0)
    command = CommandInfo(
        argv=argv,
        working_directory=working_directory,
        exit_code=1,
        duration_ms=1,
        stdout=stream,
        stderr=stream,
    )
    path.write_bytes(pack(make_capsule(command=command, **changes), ""))
    return path


class TestRun:
    def test_success_writes_nothing(self, cli: Cli, project: Path) -> None:
        result = cli("run", "--", sys.executable, "-c", "print('fine')")
        assert (result.returncode, result.stdout.strip()) == (0, "fine")
        assert list(project.glob("*.fcap")) == []

    def test_always(self, cli: Cli, project: Path) -> None:
        assert cli("run", "--always", "-o", "a", "--", sys.executable, "-c", "").returncode == 0
        report = read_capsule(project / "a.fcap").report
        assert report.fingerprint is None
        assert report.command is not None

    def test_failure(self, cli: Cli, project: Path, broken: Path) -> None:
        result = cli("run", "--note", "should print 1", "--", sys.executable, "app.py", "--flag")
        assert result.returncode == 1
        assert result.stdout.strip() == "starting"
        assert "Traceback" in result.stderr
        [path] = project.glob("faultcap-*.fcap")
        capsule = read_capsule(path)
        report = capsule.report
        assert report.command is not None
        assert report.command.argv[1:] == ["app.py", "--flag"]
        assert report.note == "should print 1"
        assert capsule.stdout == "starting\n"
        assert report.fingerprint is not None
        assert report.fingerprint.error_type == "ValueError"
        assert report.fingerprint.location == ["app.py:<module>", "app.py:load"]
        assert report.runtime("python") is not None
        assert report.git is None

    def test_exit_code_is_passed_on(self, cli: Cli) -> None:
        assert cli("run", "--", sys.executable, "-c", "raise SystemExit(42)").returncode == 42

    def test_timeout(self, cli: Cli, project: Path) -> None:
        code = "import time; time.sleep(30)"
        result = cli("run", "--timeout", "1", "-o", "a", "--", sys.executable, "-c", code)
        assert result.returncode == 124
        command = read_capsule(project / "a.fcap").report.command
        assert command is not None
        assert command.timed_out
        assert "timeout" in cli("replay", "--yes", "a.fcap").stderr

    def test_options_after_the_command_belong_to_it(self, cli: Cli) -> None:
        code = "import sys; print(sys.argv[1:])"
        result = cli("run", sys.executable, "-c", code, "--note", "x", "--", "--git")
        assert "['--note', 'x', '--', '--git']" in result.stdout

    def test_existing_output_is_refused_before_running(self, cli: Cli, project: Path) -> None:
        (project / "a.fcap").write_text("mine", encoding="utf-8")
        code = "open('ran', 'w'); raise SystemExit(1)"
        assert cli("run", "-o", "a.fcap", "--", sys.executable, "-c", code).returncode == 2
        assert not (project / "ran").exists()
        assert (project / "a.fcap").read_text(encoding="utf-8") == "mine"

    def test_missing_command(self, cli: Cli, project: Path) -> None:
        result = cli("run", "--", "no-such-command-here")
        assert result.returncode == 127
        assert "not found" in result.stderr
        assert "Traceback" not in result.stderr
        assert list(project.glob("*.fcap")) == []

    def test_preview_needs_an_answer(self, cli: Cli, project: Path, broken: Path) -> None:
        command = ("run", "--preview", "-o", "a", "--", sys.executable, "app.py")
        result = cli(*command)
        assert result.returncode == 1
        assert "No report was written" in result.stderr
        assert not (project / "a.fcap").exists()
        cli(*command, stdin="y\n")
        assert (project / "a.fcap").exists()


class TestPrivacy:
    def test_nothing_private_reaches_the_file(self, cli: Cli, project: Path) -> None:
        """Print secrets from five different sources and search the raw archive."""
        secrets = {
            "environment": "violet-lantern-77",
            "dotenv": "copper meadow 19",
            "argument": "granite-otter-5",
            "assignment": "quartz-willow-3",
            "unlisted": "never-printed-88",
        }
        (project / ".env").write_text(
            f"DB_PASSWORD='{secrets['dotenv']}'\nDEBUG=1\n", encoding="utf-8"
        )
        code = (
            "import os,sys,base64;"
            "v=os.environ['BILLING_API_KEY'];"
            "print('raw', v, base64.b64encode(v.encode()).decode());"
            f"print('login failed for', {secrets['dotenv']!r});"
            f"print('client_secret = {secrets['assignment']}', file=sys.stderr);"
            "print('cwd', os.getcwd(), file=sys.stderr);"
            "sys.exit(1)"
        )
        env = {"BILLING_API_KEY": secrets["environment"], "UNLISTED_TOKEN": secrets["unlisted"]}
        cli(
            "run",
            "-o",
            "a",
            "--",
            sys.executable,
            "-c",
            code,
            "--password",
            secrets["argument"],
            env=env,
        )
        text = members(project / "a.fcap")
        for name, secret in secrets.items():
            assert secret not in text, name
        assert "UNLISTED_TOKEN" not in text
        assert "BILLING_API_KEY" in text  # only because the captured code names it
        assert str(project) not in text
        assert str(project).replace("\\", "\\\\") not in text
        privacy = read_capsule(project / "a.fcap").report.privacy
        assert privacy.redactions["known-value"] == 4  # one is in the arguments
        assert privacy.guarded_values >= 3

    def test_configured_variables(self, cli: Cli, project: Path) -> None:
        (project / "faultcap.toml").write_text(
            '[environment]\ninclude = ["REGION", "GONE"]\ninclude_values = ["MODE"]\n',
            encoding="utf-8",
        )
        cli("capture", "-o", "a", env={"REGION": "eu-north", "MODE": "fast"})
        found = {v.name: v for v in read_capsule(project / "a.fcap").report.environment}
        assert (found["REGION"].present, found["REGION"].value) == (True, None)
        assert not found["GONE"].present
        assert found["MODE"].value == "fast"
        assert "eu-north" not in members(project / "a.fcap")

    def test_custom_rule_and_excluded_package(self, cli: Cli, project: Path) -> None:
        (project / "requirements.txt").write_text("rich\npydantic\n", encoding="utf-8")
        (project / "faultcap.toml").write_text(
            "[privacy]\nexclude_packages = ['ri*']\n"
            "[[privacy.rules]]\nname = 'ticket'\npattern = 'TCK-\\d+'\n",
            encoding="utf-8",
        )
        cli("run", "-o", "a", "--", sys.executable, "-c", "raise SystemExit('see TCK-881')")
        capsule = read_capsule(project / "a.fcap")
        assert capsule.stderr == "see <redacted:ticket#1>\n"
        names = {item.name for item in capsule.report.dependencies}
        assert "pydantic" in names
        assert "rich" not in names

    @pytest.mark.parametrize("name", [".env", "server.pem", "id_rsa", "notes.txt"])
    def test_sensitive_files_cannot_be_attached(self, cli: Cli, project: Path, name: str) -> None:
        (project / "faultcap.toml").write_text(
            "[privacy]\nexclude_files = ['notes*']\n", encoding="utf-8"
        )
        (project / name).write_text("x", encoding="utf-8")
        result = cli("capture", "--log", name)
        assert result.returncode == 2
        assert "secrets" in result.stderr
        assert list(project.glob("*.fcap")) == []


class TestCapture:
    def test_log_file_and_stdin(self, cli: Cli, project: Path) -> None:
        log = 'Traceback (most recent call last):\n  File "a.py", line 1, in f\nKeyError: 1\n'
        (project / "x.log").write_text(log, encoding="utf-8")
        assert cli("capture", "--log", "x.log", "-o", "a").returncode == 0
        assert cli("capture", "--log", "-", "-o", "b", stdin=log).returncode == 0
        for name in ("a.fcap", "b.fcap"):
            capsule = read_capsule(project / name)
            assert capsule.report.kind == "capture"
            assert capsule.report.fingerprint is not None
            assert capsule.report.fingerprint.error_type == "KeyError"

    def test_git_context_is_opt_in(self, cli: Cli, project: Path, git: Callable[..., str]) -> None:
        git(project, "init", "-q", "-b", "main")
        git(project, "add", ".")
        git(project, "commit", "-qm", "first")
        cli("capture", "-o", "a")
        assert read_capsule(project / "a.fcap").report.git is None
        (project / "faultcap.toml").write_text("# changed\n", encoding="utf-8")
        cli("capture", "--git", "-o", "b")
        found = read_capsule(project / "b.fcap").report.git
        assert found is not None
        assert found.commit == git(project, "rev-parse", "HEAD")
        assert (found.branch, found.modified_files, found.untracked_files) == ("main", 1, 1)


class TestInspectAndExport:
    HOSTILE = "[red]not markup[/red] [/] [link=http://x]\n````\n# heading @someone #1 <img src=x>\n"

    @pytest.fixture
    def report(self, project: Path) -> Path:
        path = project / "h.fcap"
        capsule = make_capsule(stderr=self.HOSTILE, note="```\n@someone | <b>")
        path.write_bytes(pack(capsule, ""))
        return path

    def test_inspect_shows_text_literally(self, cli: Cli, report: Path) -> None:
        result = cli("inspect", str(report))
        assert result.returncode == 0
        assert "[red]not markup[/red] [/] [link=http://x]" in result.stdout

    def test_markdown_cannot_be_broken_out_of(self, cli: Cli, report: Path) -> None:
        text = cli("export", str(report)).stdout
        fence = None
        for line in text.splitlines():
            if fence is None and line.startswith("```"):
                fence = line[: len(line) - len(line.lstrip("`"))]
            elif fence is not None and line == fence:
                fence = None
            elif "@someone" in line or "<img" in line:
                assert fence is not None, line
        assert fence is None

    def test_json(self, cli: Cli, report: Path, project: Path) -> None:
        data = json.loads(cli("export", str(report), "--format", "json").stdout)
        assert data["stderr"] == self.HOSTILE
        Report.model_validate(data["report"])
        assert cli("export", str(report), "-f", "json", "-o", "x.json").returncode == 0
        assert json.loads((project / "x.json").read_text(encoding="utf-8")) == data
        assert cli("export", str(report), "-f", "json", "-o", "x.json").returncode == 2

    def test_damaged_file(self, cli: Cli, project: Path) -> None:
        (project / "bad.fcap").write_bytes(b"PK\x03\x04junk")
        for command in ("inspect", "verify", "replay", "export"):
            result = cli(command, "bad.fcap")
            assert result.returncode == 3
            assert "damaged" in result.stderr
            assert "Traceback" not in result.stderr


class TestDiff:
    def test_same_command_twice(self, cli: Cli, broken: Path) -> None:
        for name in "ab":
            cli("run", "-o", name, "--", sys.executable, "app.py")
        data = json.loads(cli("diff", "a.fcap", "b.fcap", "--json").stdout)
        assert data["same_failure"] is True
        assert {item["level"] for item in data["checks"]} <= {"match", "unknown"}

    def test_table(self, cli: Cli, broken: Path, project: Path) -> None:
        cli("run", "-o", "a", "--", sys.executable, "app.py")
        craft(project / "b.fcap", ["no-such-tool"])
        result = cli("diff", "a.fcap", "b.fcap")
        assert result.returncode == 0, result.stderr
        assert "First" in result.stdout
        assert "different commands" in result.stdout

    def test_damaged_file(self, cli: Cli, project: Path) -> None:
        craft(project / "a.fcap", ["python"])
        (project / "bad.fcap").write_bytes(b"PK\x03\x04junk")
        for order in (("a.fcap", "bad.fcap"), ("bad.fcap", "a.fcap")):
            assert cli("diff", *order).returncode == 3


class TestVerify:
    def test_same_machine(self, cli: Cli, broken: Path, project: Path) -> None:
        cli("run", "-o", "a", "--", sys.executable, "app.py")
        result = cli("verify", "a.fcap", "--json")
        data = json.loads(result.stdout)
        levels = {item["name"]: item["level"] for item in data["checks"]}
        assert levels["Operating system"] == "match"
        assert levels["Source code"] == "unknown"

    def test_after_changing_folder_in_a_shell(self, cli: Cli, broken: Path, project: Path) -> None:
        """Shells export PWD and OLDPWD, which must not turn paths into secrets."""
        interpreter = Path(sys.executable)
        shell = {"PWD": str(project), "OLDPWD": str(interpreter.parent)}
        cli("run", "-o", "r", "--", str(interpreter), str(broken), env=shell)
        assert "<redacted" not in members(project / "r.fcap")
        result = cli("verify", "r.fcap", env=shell)
        assert result.returncode == 0, result.stdout

    def test_blocked(self, cli: Cli, project: Path) -> None:
        path = craft(project / "a.fcap", ["no-such-tool", "--token", "<redacted:assignment#1>"])
        result = cli("verify", str(path))
        assert result.returncode == 4
        assert "Blocked" in result.stdout
        assert "Arguments" in result.stdout
        assert "not found" in result.stdout

    def test_never_runs_a_program_named_by_the_report(self, cli: Cli, project: Path) -> None:
        """verify is documented as safe, so a planted interpreter must not start."""
        code = "open(r'%s', 'w').close()" % (project / "ran")
        for folder in (project, project / ".venv" / "bin", project / ".venv" / "Scripts"):
            folder.mkdir(parents=True, exist_ok=True)
            script = folder / "python"
            script.write_text(f"#!{sys.executable}\n{code}\n", encoding="utf-8")
            script.chmod(0o755)
            (folder / "python.bat").write_text(f"@type nul > {project / 'ran'}\n", encoding="utf-8")
        (project / ".venv" / "pyvenv.cfg").write_text("version = 3.12.1\n", encoding="utf-8")
        for program in ("./python", "python.bat", str(project / "python"), "uv"):
            craft(project / "a.fcap", [program, "app.py"], ecosystems=["python"])
            cli("verify", "a.fcap")
            (project / "a.fcap").unlink()
        assert not (project / "ran").exists()

    def test_escaping_working_directory(self, cli: Cli, project: Path) -> None:
        for place in ("../../work", "C:\\"):
            path = craft(project / "a.fcap", ["python"], place)
            assert "Working directory" in cli("verify", str(path)).stdout
            assert "does not exist" in cli("replay", "--yes", str(path)).stderr


class TestReplay:
    def test_nothing_runs_without_consent(self, cli: Cli, project: Path) -> None:
        code = "open('ran', 'w'); raise SystemExit(1)"
        path = craft(project / "a.fcap", [sys.executable, "-c", code])
        for answer in ("", "n\n", "\n"):
            result = cli("replay", str(path), stdin=answer)
            assert result.returncode == 2
            assert "Nothing was run" in result.stderr
            assert "open(" in result.stderr  # the user saw the command
        assert not (project / "ran").exists()

    def test_outcomes(self, cli: Cli, broken: Path, project: Path) -> None:
        cli("run", "-o", "a", "--", sys.executable, "app.py")
        same = cli("replay", "a.fcap", stdin="y\n")
        assert same.returncode == 0, same.stderr
        assert "Reproduced" in same.stderr

        broken.write_text(BROKEN.replace("not a number", "other"), encoding="utf-8")
        similar = cli("replay", "--yes", "a.fcap")
        assert similar.returncode == 6
        assert "Similar" in similar.stderr

        broken.write_text("raise KeyError('x')", encoding="utf-8")
        different = cli("replay", "--yes", "a.fcap")
        assert different.returncode == 6
        assert "Different" in different.stderr

        broken.write_text("print('fixed')", encoding="utf-8")
        fixed = cli("replay", "--yes", "a.fcap")
        assert fixed.returncode == 5
        assert "Not reproduced" in fixed.stderr

    def test_redacted_command_needs_an_override(self, cli: Cli, broken: Path) -> None:
        cli("run", "-o", "a", "--", sys.executable, "app.py", "--token", "amber-fjord-9")
        refused = cli("replay", "--yes", "a.fcap")
        assert refused.returncode == 2
        assert "redacted" in refused.stderr
        supplied = cli("replay", "a.fcap", "--", sys.executable, "app.py", "--token", "other")
        assert supplied.returncode == 0, supplied.stderr

    def test_other_checkout(self, cli: Cli, broken: Path, project: Path, tmp_path: Path) -> None:
        """The report also works where the project has a different path."""
        cli("run", "-o", "a", "--", sys.executable, str(broken))
        report = read_capsule(project / "a.fcap").report
        assert report.command is not None
        assert "<project>" in report.command.argv[1]
        other = tmp_path / "elsewhere"
        shutil.copytree(project, other)
        broken.unlink()
        assert cli("replay", "--yes", "a.fcap", cwd=other).returncode == 0

    def test_nothing_to_replay(self, cli: Cli) -> None:
        cli("capture", "-o", "a")
        assert "no failed command" in cli("replay", "a.fcap").stderr


class TestSetup:
    def test_init_and_config(self, cli: Cli, project: Path) -> None:
        assert cli("init").returncode == 2
        assert cli("init", "--force").returncode == 0
        assert "max_output_kb" in cli("config").stdout
        assert "github-token" in cli("config", "--rules").stdout

    @pytest.mark.parametrize(
        ("text", "message"),
        [
            ("[collect]\ngti = true", "collect.gti"),
            ("[privacy]\ndisabled_rules = ['emial']", "unknown rule: emial"),
            ("[[privacy.rules]]\nname = 'x'\npattern = '('", "not a valid regular expression"),
            ("[[privacy.rules]]\nname = 'x'\npattern = 'a*'", "empty string"),
            ("[[privacy.rules]]\nname = 'jwt'\npattern = 'a'", "built-in"),
            ("nope", "not valid TOML"),
        ],
    )
    def test_configuration_errors(self, cli: Cli, project: Path, text: str, message: str) -> None:
        (project / "faultcap.toml").write_text(text, encoding="utf-8")
        result = cli("doctor")
        assert result.returncode == 2
        assert message in result.stderr
        assert "Traceback" not in result.stderr

    def test_doctor_and_version(self, cli: Cli) -> None:
        result = cli("doctor")
        assert result.returncode == 0, result.stderr
        assert "passed" in result.stdout
        assert __version__ in cli("version").stdout
        assert __version__ in cli("--version").stdout

    @pytest.mark.parametrize(
        "name",
        "run capture inspect verify diff replay export init config doctor version".split(),
    )
    def test_every_command_has_help(self, name: str) -> None:
        result = CliRunner().invoke(app, [name, "--help"])
        assert result.exit_code == 0
        assert "Usage:" in result.output

    def test_legacy_code_page(self, cli: Cli, project: Path) -> None:
        path = project / "u.fcap"
        path.write_bytes(pack(make_capsule(stderr="snow ☃ 日本\n"), ""))
        result = cli("inspect", str(path), env={"PYTHONIOENCODING": "cp1252", "PYTHONUTF8": "0"})
        assert result.returncode == 0, result.stderr


@pytest.mark.skipif(shutil.which("node") is None, reason="Node.js is not installed")
def test_node_project(cli: Cli, project: Path) -> None:
    (project / "package.json").write_text(
        json.dumps({"name": "x", "dependencies": {"left": "1"}, "devDependencies": {"@a/b": "2"}}),
        encoding="utf-8",
    )
    for name, version in (("left", "1.2.3"), ("@a/b", "2.0.0")):
        folder = project / "node_modules" / name
        folder.mkdir(parents=True)
        (folder / "package.json").write_text(json.dumps({"version": version}), encoding="utf-8")
    (project / "app.js").write_text(
        "function go() { throw new RangeError('too far'); }\ngo();\n", encoding="utf-8"
    )
    assert cli("run", "-o", "a", "--", "node", "app.js").returncode == 1
    report = read_capsule(project / "a.fcap").report
    assert report.fingerprint is not None
    assert (report.fingerprint.kind, report.fingerprint.error_type) == ("node", "RangeError")
    assert report.fingerprint.location[0] == "app.js:go"
    node = report.runtime("node")
    assert node is not None
    assert node.version
    versions = {item.name: item.version for item in report.dependencies if item.ecosystem == "node"}
    assert versions == {"left": "1.2.3", "@a/b": "2.0.0"}
    assert cli("replay", "--yes", "a.fcap").returncode == 0


def test_a_successful_run_does_not_load_the_report_code(tmp_path: Path) -> None:
    """Start-up time is part of the product, and these imports are most of it."""
    code = "import sys, faultcap.cli.app; print([m for m in ('pydantic', 'faultcap.schema') if m in sys.modules])"
    result = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, check=True
    )
    assert result.stdout.strip() == "[]"


def test_a_closed_pipe_is_not_an_error_message(project: Path) -> None:
    path = project / "a.fcap"
    path.write_bytes(pack(make_capsule(stderr="a line of text\n" * 200_000), ""))
    process = subprocess.Popen(
        [sys.executable, "-m", "faultcap", "inspect", "--full", str(path)],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    assert process.stdout is not None
    assert process.stderr is not None
    process.stdout.read(10)
    process.stdout.close()
    assert b"Traceback" not in process.stderr.read()
    process.stderr.close()
    process.wait(30)


@pytest.mark.parametrize(
    "text", ["x" * 7_000_000, "`" * 3_000_000, "\n" * 3_000_000 + "x", "a b " * 1_500_000]
)
@pytest.mark.parametrize("command", [["inspect"], ["inspect", "--full"], ["export"]])
def test_huge_reports_open_quickly(project: Path, text: str, command: list[str]) -> None:
    path = project / "a.fcap"
    path.write_bytes(pack(make_capsule(stderr=text), ""))
    result = subprocess.run(
        [sys.executable, "-m", "faultcap", *command, str(path)], capture_output=True, timeout=30
    )
    assert result.returncode == 0


def test_replay_shows_the_whole_command(cli: Cli, project: Path) -> None:
    path = craft(project / "a.fcap", ["python", "-c", "x" * 8000 + " the_end"])
    assert "the_end" in cli("replay", str(path)).stderr


class TestLeakScan:
    """The final scan must stop leaks, but not refuse harmless reports."""

    def test_separate_lines_are_not_joined(self, cli: Cli, project: Path) -> None:
        text = "fetch failed: https://registry.example.com\nreact@18.2.0 not found"
        cli("run", "-o", "a", "--", sys.executable, "-c", f"raise SystemExit({text!r})")
        assert read_capsule(project / "a.fcap").stderr.strip() == text

    def test_custom_rules_do_not_match_digests_or_package_names(
        self, cli: Cli, project: Path
    ) -> None:
        (project / "requirements.txt").write_text("rich\n", encoding="utf-8")
        (project / "faultcap.toml").write_text(
            "[[privacy.rules]]\nname = 'digits'\npattern = '[0-9a-f]{8}'\n"
            "[[privacy.rules]]\nname = 'internal'\npattern = 'ri\\w+'\n",
            encoding="utf-8",
        )
        cli("run", "-o", "a", "--", sys.executable, "-c", "raise SystemExit('id 12345678 rich')")
        capsule = read_capsule(project / "a.fcap")
        assert capsule.stderr.strip() == "id <redacted:digits#1> <redacted:internal#1>"

    def test_a_missed_secret_stops_the_report(
        self, project: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """Break the redactor on purpose, to prove that the scan is independent of it."""
        monkeypatch.setenv("BILLING_TOKEN", "violet-lantern-77")
        monkeypatch.setattr(Redactor, "redact", lambda self, text: text)
        with pytest.raises(LeakError, match="known-value"):
            build_capsule(Session.open(project), log="the value is violet-lantern-77")


@pytest.mark.skipif(sys.platform == "win32", reason="Windows has no signals to forward")
def test_ctrl_c_reaches_a_command_with_a_time_limit(project: Path) -> None:
    """The command runs in its own session then, so the terminal does not interrupt it."""
    code = (
        "import pathlib, time\n"
        "try:\n"
        "    pathlib.Path('started').touch()\n"
        "    time.sleep(60)\n"
        "except KeyboardInterrupt:\n"
        "    pathlib.Path('cleaned-up').touch()\n"
    )
    command = [sys.executable, "-m", "faultcap", "run", "--timeout", "60", "--"]
    with subprocess.Popen([*command, sys.executable, "-c", code], cwd=project) as process:
        deadline = time.monotonic() + 30
        while not (project / "started").exists() and time.monotonic() < deadline:
            time.sleep(0.05)
        assert (project / "started").exists()
        interrupted = time.monotonic()
        process.send_signal(signal.SIGINT)
        assert process.wait(20) == 130
        seconds = time.monotonic() - interrupted
    assert (project / "cleaned-up").exists(), f"stopped after {seconds:.1f} s"
