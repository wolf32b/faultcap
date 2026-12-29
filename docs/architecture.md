# Architecture

![Faultcap's modules and how data moves through them](../assets/architecture.svg)

| Package | Responsibility |
|---|---|
| `cli` | Options, exit codes, terminal output. No logic that other code would need |
| `core/runner.py` | Starts commands, copies output within fixed limits, handles timeouts |
| `core/session.py` | Finds the project and its settings, and prepares a redactor |
| `core/capture.py` | Builds a report from all sources and runs the final leak scan |
| `core/fingerprint.py` | Reduces a failure to its stable parts and compares two of them |
| `collectors` | Facts that do not depend on an ecosystem |
| `adapters` | One module per ecosystem, behind a small protocol |
| `privacy` | Rules, known secret values and path placeholders |
| `capsule` | Writing and validating `.fcap` files |
| `verify` | Compatibility checks, comparing two reports, and replay |
| `exporters` | Markdown and JSON |
| `schema.py` | Pydantic models of the report. The JSON Schema is generated from them |

Two rules hold the design together:

1. **Free text passes through `Redactor` before it enters a `Report`.** Nothing is redacted later, so
   no unredacted report ever exists.
2. **`capsule.archive.unpack` is the only way in for a received file.** Whatever it returns is
   validated and free of control characters.

## Adding an ecosystem

Create `adapters/go.py` with a class that implements `Adapter` from `adapters/base.py`:

- `detect` says whether the project or command belongs to it.
- `collect` returns runtimes, dependencies, manifest names and setup commands. It must not change the
  project, use the network, or run a path from an untrusted report (`target.trusted` is false then).
- `parse_failure` recognises error output, or returns `None`.

Add an instance to `ADAPTERS` in `adapters/__init__.py`. Reports, `verify`, `replay` and `doctor` then
use it without further changes. Add tests with real error output.

## Decisions

**The name.** The project began as "ReproLens". A search in December 2026 found 17 GitHub repositories
matching that name, two of them bug reporting tools, so it became Faultcap, short for fault capsule.

**No source code in capsules.** It keeps reports small and safe to share, and other tools already
replay snapshots. The cost is that the recipient needs access to the code.

**Explain instead of sandbox.** Faultcap compares conditions and lets the recipient decide. Recreating
an environment is a different, much larger product.

**ZIP, not a custom container.** Every system can open it, and Python can validate it without
dependencies.

**Python's standard library where possible.** The only dependencies are Typer, Rich and Pydantic.

**Late imports in `cli/app.py`.** Most wrapped commands succeed. Code that only a report needs is
loaded when a report is made.

**Separate output streams.** Standard output and error are stored apart, as programs intend them.
Their exact interleaving is lost.
