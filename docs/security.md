# Security model

To report a vulnerability, see [SECURITY.md](../SECURITY.md).

## Opening a report from someone else

A `.fcap` file is untrusted input. `inspect`, `verify`, `diff` and `export` never run anything from it.

| Threat | Protection |
|---|---|
| Path traversal, links, overwriting files | Nothing is extracted. The archive is read in memory, and any member that is not one of five known names, or not a regular file, causes a refusal |
| Decompression bombs | At most 16 MB for the file and 8 MB for each member. Bytes are counted while decompressing, so false sizes in the header do not help |
| Malformed or damaged files | Size, format version, checksums, text encoding and the full schema are checked before anything is shown. The tests include 3,000 randomly damaged files |
| Terminal escape sequences | Control, invisible and direction-changing characters are removed from every string on reading |
| Broken-out Markdown | Exported text is escaped or fenced, so a report cannot add links, images or mentions |
| Misleading commands | `replay` shows the exact command and directory, and runs only after you agree. Without a terminal it refuses, unless you pass `--yes` |
| Leaving the project | A working directory outside your checkout is refused |
| Contacting a server | A program path from the report is looked at only if it lies inside your checkout. On Windows, merely checking whether `\\server\share\x.exe` exists would send your credentials to that server |
| Slow or huge values | Text lengths, list lengths and numbers are limited by the schema |

`verify` looks up program names from the report on your `PATH`. It starts only known tools
(`python`, `node`, `npm`, `docker`, `rustc`, `go`, `java`) found there, and only to ask for their version.
It never starts a path given by the report. For the Java version probe, Faultcap blanks
`JAVA_TOOL_OPTIONS`, `_JAVA_OPTIONS` and `JDK_JAVA_OPTIONS` to avoid loading extra JVM options or agents.

Faultcap skips `rustc --version` if the working directory or any parent contains
`rust-toolchain.toml` or `rust-toolchain`, or if it cannot check. These files can tell rustup to run
a local compiler or download a toolchain. For other Rust probes Faultcap sets
`RUSTUP_AUTO_INSTALL=0`. For the Go version probe, Faultcap sets `GOTOOLCHAIN=local` to prevent
Go from downloading a different toolchain.

**The checksums detect damage, not forgery.** Anyone can create a valid capsule with any content.
Reports are not signed, so trust one as much as you trust the person who sent it.

**`replay` runs a real command with your permissions.** There is no sandbox. Read the command. If you
do not trust the sender, use a disposable machine or container.

## Creating a report

- Commands start from an argument list, never through a shell. On Windows, batch files such as
  `npm.cmd` are interpreted by `cmd.exe`, so arguments with characters that it would interpret are
  refused.
- Program names are looked up on `PATH` only. A `git.exe` planted in the current directory is ignored.
- Git runs with file system monitors and hooks switched off, because a repository's configuration can
  name programs to run.
- The Python probe ignores the current directory and `PYTHON*` variables.
- Report files are readable only by you on Linux and macOS, and existing files are never replaced
  without `--force`.

## Outside the model

Faultcap does not protect against a hostile program you choose to run, a compromised computer, or
someone who can already change your environment, `PATH` or `faultcap.toml`.
