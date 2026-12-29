"""The ``faultcap`` command."""

from __future__ import annotations

import contextlib
import dataclasses
import errno
import io
import json
import os
import platform
import sys
from datetime import datetime
from enum import StrEnum
from pathlib import Path
from typing import TYPE_CHECKING, Annotated, BinaryIO, NoReturn

import typer

from faultcap import __version__
from faultcap.config import CONFIG_NAME, TEMPLATE
from faultcap.core.runner import OutputBuffer, decode, run_command
from faultcap.core.session import Session
from faultcap.errors import FaultcapError

# Most wrapped commands succeed and need no report. Everything only a report
# needs is imported inside the commands, to keep the start-up time low.
if TYPE_CHECKING:
    from faultcap.schema import Capsule

app = typer.Typer(
    name="faultcap",
    help="Turn a failing command into a portable, privacy-safe report.",
    no_args_is_help=True,
    add_completion=False,
    pretty_exceptions_enable=False,
    rich_markup_mode=None,
)

# Options come before the command, so the command keeps its own options.
_COMMAND_FIRST = {"allow_interspersed_args": False}

ReportFile = Annotated[Path, typer.Argument(metavar="REPORT", help="A .fcap file.")]
OutputOption = Annotated[
    Path | None, typer.Option("--output", "-o", help="Where to write the report.")
]
ForceOption = Annotated[bool, typer.Option("--force", help="Replace an existing file.")]
NoteOption = Annotated[
    str | None, typer.Option("--note", "-n", help="Describe what you expected to happen.")
]
GitOption = Annotated[
    bool | None,
    typer.Option("--git/--no-git", help="Record the commit, branch and number of changes."),
]
PreviewOption = Annotated[
    bool, typer.Option("--preview", help="Show the full report and ask before writing it.")
]
TimeoutOption = Annotated[
    float | None,
    typer.Option("--timeout", min=0.1, help="Stop the command after this many seconds."),
]


class ExportFormat(StrEnum):
    MARKDOWN = "markdown"
    JSON = "json"


def _binary(stream: object) -> BinaryIO | None:
    return getattr(stream, "buffer", None)


def _default_name() -> Path:
    return Path(f"faultcap-{datetime.now():%Y%m%d-%H%M%S}.fcap")


def _save(
    session: Session, capsule: Capsule, output: Path | None, *, force: bool, preview: bool
) -> bool:
    """Write a capsule. Returns False when the user declined after the preview."""
    from faultcap.capsule.archive import pack, write_private
    from faultcap.cli import render
    from faultcap.exporters.text import to_markdown

    console = render.err()
    if preview or session.config.privacy.preview:
        render.inspect(console, capsule, full=True)
        console.print()
        # Without an answer, nothing is written.
        if not _confirm("Write this report?"):
            console.print("No report was written.")
            return False
    path = output or _default_name()
    if not path.suffix:
        path = path.with_suffix(".fcap")
    data = pack(capsule, to_markdown(capsule))
    write_private(path, data, overwrite=force)
    render.saved(console, capsule, str(path), len(data))
    return True


def _confirm(question: str) -> bool:
    try:
        return typer.confirm(question, default=False, err=True)
    except typer.Abort:
        return False


@app.command(context_settings=_COMMAND_FIRST)
def run(
    command: Annotated[
        list[str], typer.Argument(metavar="COMMAND...", help="The command, usually after '--'.")
    ],
    output: OutputOption = None,
    force: ForceOption = False,
    note: NoteOption = None,
    git: GitOption = None,
    preview: PreviewOption = False,
    always: Annotated[
        bool, typer.Option("--always", help="Write a report even if the command succeeds.")
    ] = False,
    timeout: TimeoutOption = None,
) -> None:
    """Run a command and write a report if it fails.

    Exits with the command's own exit code, so it can wrap a step in a script or in CI.
    """
    session = Session.open()
    if output and output.exists() and not force:
        # Find out before a long command, not after it.
        raise FaultcapError(f"{output} already exists.", hint="Use --force to replace it.")
    result = run_command(
        command,
        cwd=Path.cwd(),
        limit=session.config.collect.max_output_kb * 1024,
        timeout=timeout,
        echo_stdout=_binary(sys.stdout),
        echo_stderr=_binary(sys.stderr),
    )
    if not result.failed and not always:
        typer.secho("faultcap: the command succeeded, so no report was written", err=True, dim=True)
        raise typer.Exit(0)
    from faultcap.core.capture import build_capsule

    try:
        capsule = build_capsule(session, result=result, note=note, include_git=git)
        _save(session, capsule, output, force=force, preview=preview)
    except FaultcapError as problem:
        # The command's result matters more to a calling script than ours.
        _error(problem)
        raise typer.Exit(result.shell_exit_code or problem.exit_code) from problem
    raise typer.Exit(result.shell_exit_code)


@app.command()
def capture(
    output: OutputOption = None,
    force: ForceOption = False,
    note: NoteOption = None,
    log: Annotated[
        Path | None, typer.Option("--log", help="Attach a log file, redacted. Use - for stdin.")
    ] = None,
    git: GitOption = None,
    preview: PreviewOption = False,
) -> None:
    """Write a report about this environment without running a command."""
    from faultcap.core.capture import build_capsule

    session = Session.open()
    text = None
    if log is not None:
        limit = session.config.collect.max_output_kb * 1024
        text = _read_log(log, session, limit)
    capsule = build_capsule(session, note=note, log=text, include_git=git)
    if not _save(session, capsule, output, force=force, preview=preview):
        raise typer.Exit(1)


def _read_log(log: Path, session: Session, limit: int) -> str:
    from faultcap.privacy.sources import is_sensitive_file

    buffer = OutputBuffer(limit)
    if str(log) == "-":
        source = _binary(sys.stdin)
        while source is not None and (data := source.read(65536)):
            buffer.write(data)
        return decode(buffer.finish()[0])
    extra = session.config.privacy.exclude_files
    try:
        resolved = log.resolve(strict=True)
        if is_sensitive_file(log, extra) or is_sensitive_file(resolved, extra):
            raise FaultcapError(f"{log} looks like a file of secrets, so it was not attached.")
        with resolved.open("rb") as handle:
            while data := handle.read(65536):
                buffer.write(data)
    except OSError as error:
        raise FaultcapError(f"Cannot read {log}: {error.strerror or error}") from error
    return decode(buffer.finish()[0])


@app.command()
def inspect(
    report: ReportFile,
    full: Annotated[bool, typer.Option("--full", help="Show all output and packages.")] = False,
) -> None:
    """Show what a report contains. Never runs anything from it."""
    from faultcap.capsule.archive import read_capsule
    from faultcap.cli import render

    render.inspect(render.out(), read_capsule(report), full=full)


@app.command()
def verify(
    report: ReportFile,
    strict: Annotated[
        bool, typer.Option("--strict", help="Also exit with code 4 for major differences.")
    ] = False,
    as_json: Annotated[bool, typer.Option("--json", help="Print the result as JSON.")] = False,
) -> None:
    """Check whether a failure could be reproduced on this machine, and why not.

    Run it from your own checkout of the project. Nothing from the report is run.
    Exits with code 4 when something blocks reproduction.
    """
    from rich.text import Text

    from faultcap.capsule.archive import read_capsule
    from faultcap.cli import render
    from faultcap.verify.compat import Verdict, assess

    capsule = read_capsule(report)
    found = assess(capsule.report, Session.open())
    if as_json:
        data = {
            "verdict": found.verdict,
            "checks": [
                {
                    "name": item.name,
                    "level": item.level,
                    "captured": item.captured,
                    "here": item.here,
                    "explanation": item.explanation,
                }
                for item in found.checks
            ],
        }
        _write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n")
    else:
        render.assessment(render.out(), found)
        if found.verdict is not Verdict.BLOCKED and capsule.report.fingerprint:
            render.out().print(
                Text(
                    f"This compares conditions only. To test the failure: faultcap replay {report}",
                    "muted",
                )
            )
    if found.verdict is Verdict.BLOCKED or (strict and found.verdict is Verdict.UNCERTAIN):
        raise typer.Exit(4)


@app.command("diff")
def diff_command(
    first: Annotated[Path, typer.Argument(metavar="FIRST", help="A .fcap file.")],
    second: Annotated[Path, typer.Argument(metavar="SECOND", help="Another .fcap file.")],
    as_json: Annotated[bool, typer.Option("--json", help="Print the result as JSON.")] = False,
) -> None:
    """Compare two reports, for example from two CI jobs.

    Shows which conditions differ and whether both contain the same failure.
    Nothing from the reports is run, and this machine is not looked at.
    """
    from faultcap.capsule.archive import read_capsule
    from faultcap.cli import render
    from faultcap.verify.diff import diff

    found = diff(read_capsule(first).report, read_capsule(second).report)
    if not as_json:
        render.difference(render.out(), found)
        return
    data = {
        "same_failure": found.same_failure,
        "failure": found.failure,
        "checks": [
            {
                "name": item.name,
                "level": item.level,
                "first": item.captured,
                "second": item.here,
                "explanation": item.explanation,
            }
            for item in found.checks
        ],
    }
    _write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n")


@app.command("replay", context_settings=_COMMAND_FIRST)
def replay_command(
    report: ReportFile,
    command: Annotated[
        list[str] | None,
        typer.Argument(metavar="[-- COMMAND...]", help="Run this instead of the captured command."),
    ] = None,
    yes: Annotated[
        bool, typer.Option("--yes", "-y", help="Run without asking. Only for reports you trust.")
    ] = False,
    timeout: TimeoutOption = None,
) -> None:
    """Run the captured command here and compare the failure.

    The command comes from the report, so read it before you agree to run it.
    Exits with code 0 only if the same failure happened again, 5 if it did not,
    and 6 if the command failed in a similar or different way.
    """
    from rich.text import Text

    from faultcap.capsule.archive import read_capsule
    from faultcap.cli import render
    from faultcap.core.capture import format_command
    from faultcap.core.fingerprint import Outcome
    from faultcap.verify.replay import plan_replay, replay

    capsule = read_capsule(report)
    session = Session.open()
    override = list(command or [])
    if override[:1] == ["--"]:
        override = override[1:]
    plan = plan_replay(capsule.report, session, override)
    console = render.err()
    if plan.original_command and not yes:
        console.print(Text("This report wants to run the following command:", "warn"))
        # Written without layout, so that nothing is ever shortened or hidden.
        render.plain(console, f"{format_command(plan.argv)}\nin {plan.cwd}")
        if not _confirm("Run it on this machine?"):
            raise FaultcapError("Nothing was run.", hint="Use --yes to run without asking.")
    found = replay(
        capsule.report,
        session,
        plan,
        timeout=timeout,
        echo_stdout=_binary(sys.stdout),
        echo_stderr=_binary(sys.stderr),
    )
    render.replayed(console, found, original=plan.original_command)
    codes = {Outcome.REPRODUCED: 0, Outcome.NOT_REPRODUCED: 5}
    raise typer.Exit(codes.get(found.outcome, 6))


@app.command()
def export(
    report: ReportFile,
    format_: Annotated[
        ExportFormat, typer.Option("--format", "-f", help="Output format.")
    ] = ExportFormat.MARKDOWN,
    output: Annotated[
        Path | None, typer.Option("--output", "-o", help="Write to a file instead of the terminal.")
    ] = None,
    force: ForceOption = False,
    full: Annotated[
        bool, typer.Option("--full", help="Include all captured output in Markdown.")
    ] = False,
) -> None:
    """Convert a report to Markdown, for an issue, or to JSON."""
    from faultcap.capsule.archive import read_capsule, write_private
    from faultcap.exporters.text import to_json, to_markdown

    capsule = read_capsule(report)
    if format_ is ExportFormat.JSON:
        text = to_json(capsule)
    elif full:
        text = to_markdown(capsule, output_lines=None)
    else:
        text = to_markdown(capsule)
    if output is None:
        _write_text(text)
        return
    write_private(output, text.encode(), overwrite=force)
    typer.echo(f"Wrote {output}", err=True)


def _write_text(text: str) -> None:
    """Write UTF-8 to a pipe or file, whatever the console's code page is."""
    buffer = _binary(sys.stdout)
    if buffer is None or sys.stdout.isatty():
        sys.stdout.write(text)
    else:
        sys.stdout.flush()
        buffer.write(text.encode())
        buffer.flush()


@app.command()
def init(force: ForceOption = False) -> None:
    """Create a commented faultcap.toml in the current directory."""
    path = Path(CONFIG_NAME)
    if path.exists() and not force:
        raise FaultcapError(f"{CONFIG_NAME} already exists.", hint="Use --force to replace it.")
    path.write_text(TEMPLATE, encoding="utf-8", newline="\n")
    typer.echo(f"Created {CONFIG_NAME}. Every setting starts at its default.")
    typer.echo("Consider adding *.fcap to .gitignore.")


@app.command()
def config(
    rules: Annotated[bool, typer.Option("--rules", help="List the redaction rules.")] = False,
) -> None:
    """Show the settings in effect."""
    from rich.text import Text

    from faultcap.cli import render
    from faultcap.privacy.rules import DESCRIPTIONS

    session = Session.open()
    console = render.out()
    settings = session.config
    if rules:
        rows: list[tuple[str, str | Text]] = [
            (name, text + (" (disabled)" if name in settings.privacy.disabled_rules else ""))
            for name, text in DESCRIPTIONS.items()
        ]
        rows += [(rule.name, f"Custom: {rule.pattern}") for rule in settings.privacy.rules]
        render.pairs(console, rows)
        return
    path = session.project / CONFIG_NAME
    console.print(
        Text(
            f"Settings from {path}"
            if path.is_file()
            else f"Defaults, because {path} does not exist"
        )
    )
    for section, values in dataclasses.asdict(settings).items():
        render.heading(console, f"[{section}]")
        render.pairs(console, [(key, json.dumps(value)) for key, value in values.items()])


@app.command()
def doctor() -> None:
    """Check that Faultcap works here, and show what it would detect."""
    from rich.text import Text

    from faultcap.adapters import ADAPTERS
    from faultcap.adapters.base import Target
    from faultcap.cli import render
    from faultcap.collectors.git import collect_git
    from faultcap.collectors.system import collect_os
    from faultcap.collectors.tools import find_tool
    from faultcap.core.capture import runtime_label

    session = Session.open()
    console = render.out()
    system = collect_os()
    config_path = session.project / CONFIG_NAME
    console.print(Text.assemble(("faultcap ", "accent"), (__version__, "heading")))
    render.pairs(
        console,
        [
            ("System", f"{system.name} {system.architecture}"),
            ("Runs on", f"Python {platform.python_version()}"),
            ("Project", str(session.project)),
            ("Settings", CONFIG_NAME if config_path.is_file() else "defaults"),
        ],
    )
    render.heading(console, "Detected")
    target = Target(session.project, scope="project")
    rows: list[tuple[str, str | Text]] = []
    for adapter in ADAPTERS:
        if not adapter.detect(target):
            continue
        found = adapter.collect(target)
        for item in found.runtimes:
            count = f", {len(found.dependencies)} packages" if found.dependencies else ""
            rows.append((runtime_label(item.name), (item.version or "not found") + count))
    if find_tool("git") is None:
        rows.append(("Git", "not installed"))
    else:
        rows.append(("Git", "repository" if collect_git(session.project) else "no commits here"))
    render.pairs(console, rows)

    render.heading(console, "Privacy")
    redactor = session.redactor()
    # Assembled here so that the source never contains a token-shaped string.
    canary = "ghp" + "_" + "c4n4ry" * 6
    works = canary not in redactor.redact(f"token {canary} in output")
    render.pairs(
        console,
        [
            ("Self-test", Text("passed", "good") if works else Text("FAILED", "bad")),
            ("Guarded", f"{redactor.guarded_values} local secret value(s) will be removed"),
            ("Disabled rules", ", ".join(sorted(redactor.disabled)) or "none"),
        ],
    )
    if not works:
        raise typer.Exit(1)


@app.command()
def version() -> None:
    """Print the version."""
    typer.echo(f"faultcap {__version__}")


def _version_option(value: bool) -> None:
    if value:
        version()
        raise typer.Exit()


@app.callback()
def _root(
    show_version: Annotated[
        bool,
        typer.Option(
            "--version", callback=_version_option, is_eager=True, help="Print the version."
        ),
    ] = False,
) -> None:
    """Turn a failing command into a portable, privacy-safe report."""


def _error(problem: FaultcapError) -> None:
    from faultcap.cli import render

    render.error(problem)


def main() -> NoReturn:
    for stream in (sys.stdout, sys.stderr):
        # A legacy console code page must not turn output into a crash.
        if isinstance(stream, io.TextIOWrapper):
            with contextlib.suppress(ValueError, OSError):
                stream.reconfigure(errors="replace")
    try:
        app()
    except FaultcapError as problem:
        _error(problem)
        sys.exit(problem.exit_code)
    except KeyboardInterrupt:
        sys.exit(130)
    except OSError as problem:
        # The reader of a pipe went away, as in "faultcap inspect x | head".
        # Windows reports that as an invalid argument.
        if problem.errno not in (errno.EPIPE, errno.EINVAL):
            raise
        with contextlib.suppress(OSError):
            os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
        sys.exit(1)
    sys.exit(0)
