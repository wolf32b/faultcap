# Changelog

This project follows [Semantic Versioning](https://semver.org). Before 1.0, minor versions may contain
breaking changes, which are listed here.

## Unreleased

- Recognise Go panics and failed test diagnostics, record the local Go version, and compare
  Go module files by digest.
- Recognise Java and Kotlin JVM stack traces, including nested causes. Record the Java version
  and compare Maven and Gradle manifests by digest.
- `faultcap run -- COMMAND`, without options, starts faster.

## 0.1.2 - 2026-12-29

- Faultcap is now on PyPI: `pipx install faultcap`.
- `faultcap diff` compares two reports: which conditions differ, and whether they contain the same
  failure.
- Recognise Rust panics and compiler errors with codes such as `E0308`. Record the `rustc` version
  when no toolchain file applies and compare Cargo and Rust toolchain files by digest.

## 0.1.1 - 2026-12-29

- Fixed: paths were redacted as secrets when Faultcap was started from a shell that exports `PWD` or
  `OLDPWD`, such as bash or zsh after `cd`. `verify` could then report blockers that did not exist,
  and `replay` could ask for a command it already had. Nothing was leaked. Reports made with 0.1.0
  that show this need to be made again.
- Fixed: Ctrl-C in the moment after a command starts could end Faultcap but leave the command
  running. It is now stopped as well, after a chance to clean up.
- The source package now includes `AUTHORS.md`.

## 0.1.0 - 2026-12-29

First public release.

- `faultcap run` captures a failing command and keeps its exit code.
- `faultcap capture` reports on an environment or an existing log.
- `faultcap inspect` and `faultcap export` show a report or convert it to Markdown or JSON.
- `faultcap verify` compares the captured conditions with your machine and explains each difference.
- `faultcap replay` runs the captured command after asking, and says whether it is the same failure.
- Redaction by known local value, token shape, label and custom rule, with a final leak scan.
- The `.fcap` format, version 1, with a reader that treats every file as hostile.
- Integrations for Python, Node.js, Git and Docker.

Known limitations are listed in
[PROJECT_STATUS.md](https://github.com/wolf32b/faultcap/blob/main/PROJECT_STATUS.md).
