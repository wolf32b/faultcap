"""Terminal output.

Everything from a capsule is shown through ``Text`` objects, so it cannot be
interpreted as Rich markup. Meaning never depends on colour alone.
"""

from __future__ import annotations

import os
import sys
from typing import IO

from rich.console import Console
from rich.padding import Padding
from rich.table import Table
from rich.text import Text
from rich.theme import Theme

from faultcap.core.capture import failure_summary, format_command, runtime_label
from faultcap.core.fingerprint import Outcome
from faultcap.errors import FaultcapError
from faultcap.exporters.text import describe_result
from faultcap.schema import Capsule, Fingerprint, Report
from faultcap.verify.compat import VERDICT_TEXT, Assessment, Check, Level, Verdict
from faultcap.verify.diff import Difference
from faultcap.verify.replay import Replay

THEME = Theme(
    {
        "accent": "bold #e5484d",
        "heading": "bold",
        "muted": "grey58",
        "code": "cyan",
        "good": "green",
        "warn": "yellow",
        "bad": "bold #e5484d",
    }
)
_LEVEL_STYLE = {
    Level.MATCH: "good",
    Level.MINOR: "muted",
    Level.UNKNOWN: "warn",
    Level.MAJOR: "warn",
    Level.BLOCKER: "bad",
}
_ORDER = [Level.BLOCKER, Level.MAJOR, Level.UNKNOWN, Level.MINOR, Level.MATCH]


def _console(file: IO[str]) -> Console:
    # On Windows, Rich would try the old console API even when FORCE_COLOR asks for
    # colours in a pipe, as CI logs do.
    legacy = False if os.environ.get("FORCE_COLOR") else None
    return Console(theme=THEME, highlight=False, file=file, legacy_windows=legacy)


def out() -> Console:
    return _console(sys.stdout)


def err() -> Console:
    return _console(sys.stderr)


def error(problem: FaultcapError) -> None:
    console = err()
    console.print(Text.assemble(("error: ", "bad"), problem.message))
    if problem.hint:
        console.print(Text.assemble(("hint:  ", "muted"), problem.hint))


def heading(console: Console, title: str) -> None:
    console.print()
    console.print(Text(title, "heading"))


def clip(text: str, limit: int = 2000) -> str:
    """Bound text that Rich lays out, which takes minutes for a hostile megabyte."""
    if len(text) <= limit:
        return text
    return f"{text[:limit]} [... {len(text) - limit} more characters, use export to see them]"


def plain(console: Console, text: str, indent: str = "  ") -> None:
    """Write text of any size as it is, without layout."""
    console.file.write("".join(f"{indent}{line}\n" for line in text.split("\n")))


def pairs(console: Console, rows: list[tuple[str, str | Text]]) -> None:
    table = Table.grid(padding=(0, 3, 0, 0))
    table.add_column(style="muted", no_wrap=True)
    table.add_column(overflow="fold")
    for label, value in rows:
        table.add_row(Text(label), value if isinstance(value, Text) else Text(clip(value)))
    console.print(Padding(table, (0, 0, 0, 2), expand=False))


def redaction_text(report: Report) -> str:
    counts = report.privacy.redactions
    if not counts:
        return "nothing matched a redaction rule"
    detail = ", ".join(f"{name} {count}" for name, count in counts.items())
    return f"{sum(counts.values())} value(s): {detail}"


def saved(console: Console, capsule: Capsule, path: str, size: int) -> None:
    report = capsule.report
    console.print()
    console.print(Text.assemble(("faultcap ", "accent"), (describe_result(report), "heading")))
    rows: list[tuple[str, str | Text]] = []
    if report.fingerprint and (summary := failure_summary(report.fingerprint)):
        rows.append(("Failure", summary[:200]))
    rows += [
        ("Redacted", redaction_text(report)),
        ("Report", Text.assemble(path, (f"  {size / 1024:.1f} kB", "muted"))),
        ("Review it", Text(f"faultcap inspect {format_command([path])} --full")),
    ]
    pairs(console, rows)


def _output(console: Console, title: str, text: str, limit: int | None) -> None:
    if not text.strip():
        return
    lines = text.rstrip().splitlines()
    shown = lines if limit is None else lines[-limit:]
    heading(console, title)
    if len(shown) < len(lines):
        note = f"  last {len(shown)} of {len(lines)} lines, use --full for all"
        console.print(Text(note, "muted"))
    if limit is not None:
        shown = [clip(line, 500) for line in shown]
    plain(console, "\n".join(shown))


def inspect(console: Console, capsule: Capsule, *, full: bool = False) -> None:
    report = capsule.report
    console.print(
        Text.assemble(
            ("faultcap ", "accent"),
            (f"report {report.id[:12]}", "heading"),
            (f"  {report.created_at:%Y-%m-%d %H:%M} UTC", "muted"),
        )
    )
    if report.note:
        heading(console, "Note")
        plain(console, report.note)
    if command := report.command:
        heading(console, "Command")
        rows: list[tuple[str, str | Text]] = [
            ("Ran", format_command(command.argv)),
            ("In", command.working_directory),
            ("Result", describe_result(report)),
        ]
        pairs(console, rows)
    if (found := report.fingerprint) and (found.message or found.error_type):
        heading(console, "Failure")
        _fingerprint(console, found)

    limit = None if full else 15
    _output(console, "Standard output", capsule.stdout, limit)
    _output(console, "Standard error" if report.command else "Attached log", capsule.stderr, limit)

    heading(console, "Environment")
    rows = [("System", f"{report.os.name} {report.os.architecture}")]
    rows += [(runtime_label(item.name), item.version or "not found") for item in report.runtimes]
    if report.git:
        dirty = f", {report.git.modified_files} changed file(s)" if report.git.dirty else ""
        rows.append(("Commit", report.git.commit[:12] + dirty))
    if report.dependencies:
        direct = sum(item.direct for item in report.dependencies)
        rows.append(("Packages", f"{len(report.dependencies)}, {direct} declared by the project"))
    rows += [(v.name, v.value or ("set" if v.present else "not set")) for v in report.environment]
    pairs(console, rows)
    if full and report.dependencies:
        heading(console, "Packages")
        pairs(
            console,
            [(item.name, item.version or "not installed") for item in report.dependencies],
        )

    if report.reproduction:
        heading(console, "Reproduce")
        for number, step in enumerate(report.reproduction, 1):
            console.print(
                Padding(
                    Text.assemble(
                        f"{number}. {step.text}",
                        " " if step.code else "",
                        (clip(step.code or ""), "code"),
                    ),
                    (0, 0, 0, 2),
                    expand=False,
                )
            )
    for note in report.collection_notes:
        console.print(Text.assemble(("note: ", "warn"), note))

    heading(console, "Privacy")
    privacy = report.privacy
    rows = [
        ("Redacted", redaction_text(report)),
        ("Guarded", f"{privacy.guarded_values} local secret value(s) were searched for"),
        ("Git context", "included" if privacy.git_included else "not included"),
        ("Variable values", ", ".join(privacy.environment_values_included) or "none"),
    ]
    if privacy.disabled_rules:
        rows.append(("Disabled rules", Text(", ".join(privacy.disabled_rules), "warn")))
    pairs(console, rows)


def _fingerprint(console: Console, found: Fingerprint) -> None:
    rows: list[tuple[str, str | Text]] = []
    if found.error_type:
        rows.append(("Type", found.error_type))
    if found.message:
        rows.append(("Message", found.message[:1000]))
    if found.location:
        place = found.location[-1] if found.kind == "python" else found.location[0]
        rows.append(("Where", place))
    rows.append(("Fingerprint", found.digest))
    pairs(console, rows)


def _checks(console: Console, checks: list[Check], left: str, right: str) -> None:
    table = Table(box=None, pad_edge=False, padding=(0, 2, 0, 0), header_style="muted")
    table.add_column("")
    table.add_column("Condition", no_wrap=True)
    table.add_column(left, overflow="fold")
    table.add_column(right, overflow="fold")
    for item in sorted(checks, key=lambda check: _ORDER.index(check.level)):
        table.add_row(
            Text(item.level.value, _LEVEL_STYLE[item.level]),
            Text(item.name),
            Text(item.captured),
            Text(item.here),
        )
    console.print(table)
    reasons = [
        item for item in checks if item.explanation and item.level not in (Level.MATCH, Level.MINOR)
    ]
    if reasons:
        heading(console, "Why it matters")
        rows: list[tuple[str, str | Text]] = [(item.name, item.explanation) for item in reasons]
        pairs(console, rows)


def assessment(console: Console, found: Assessment) -> None:
    _checks(console, found.checks, "Captured", "Here")
    style = {Verdict.COMPATIBLE: "good", Verdict.UNCERTAIN: "warn", Verdict.BLOCKED: "bad"}
    console.print()
    console.print(
        Text.assemble(
            (found.verdict.value.capitalize(), style[found.verdict]),
            f"  {VERDICT_TEXT[found.verdict]}",
        )
    )


def difference(console: Console, found: Difference) -> None:
    _checks(console, found.checks, "First", "Second")
    style = {True: "good", False: "warn", None: "muted"}[found.same_failure]
    console.print()
    console.print(Text(found.failure, style))


def replayed(console: Console, found: Replay, *, original: bool) -> None:
    style = {
        Outcome.REPRODUCED: "good",
        Outcome.SIMILAR: "warn",
        Outcome.DIFFERENT: "warn",
        Outcome.NOT_REPRODUCED: "bad",
    }
    label = found.outcome.value.replace("-", " ").capitalize()
    console.print()
    console.print(
        Text.assemble(
            ("faultcap ", "accent"), (label, style[found.outcome]), f"  {found.explanation}"
        )
    )
    if not original:
        console.print(Text("The command was supplied by you, not taken from the report.", "muted"))
    if found.outcome is not Outcome.REPRODUCED:
        heading(console, "Captured")
        _fingerprint(console, found.expected)
        if found.outcome is not Outcome.NOT_REPRODUCED:
            heading(console, "Here")
            _fingerprint(console, found.actual)
