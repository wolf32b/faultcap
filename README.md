<p align="center">
  <img src="assets/banner.png" alt="Faultcap: turn any failing command into a report someone else can act on" width="820">
</p>

<p align="center">
  <a href="https://github.com/wolf32b/faultcap/actions/workflows/ci.yml"><img src="https://github.com/wolf32b/faultcap/actions/workflows/ci.yml/badge.svg" alt="CI status"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-Apache--2.0-3a3d45" alt="Apache 2.0 license"></a>
  <img src="https://img.shields.io/badge/python-3.11%2B-3a3d45" alt="Python 3.11 or newer">
</p>

Put `faultcap run --` in front of a command that fails. You get one small file with the error, the
exact conditions and the steps to reproduce it, with secrets and personal paths removed. The person
who receives it can ask their own machine **whether the failure can happen there, and if not, why**.

```console
$ faultcap run -- python sync.py        # you: writes faultcap-….fcap when the command fails
$ faultcap verify faultcap-….fcap       # them: what differs on this machine?
$ faultcap replay faultcap-….fcap       # them: is it really the same failure?
```

Everything happens on your computer. There is no account, server, telemetry or AI service.

> **Status: early release.** The format and commands may still change before 1.0.
> Read every report before you share it. No automatic redaction is complete.

## Why

"It fails on my machine" usually costs a day of questions. Which commit? Which Python? Was that
variable set? Then someone pastes a log, and the log contains a token.

Tools that print environment details answer some of those questions, but leave you to compare two
lists by eye. Faultcap does the comparison and says what matters.

![A failing command run through Faultcap](assets/cli-run.png)

The program above prints an access token and two email addresses. This is what ends up in the report:

![The report, with the token, email addresses and paths replaced](assets/cli-inspect.png)

A colleague on a later commit, without the token, runs `verify`:

![Faultcap lists the different commit and the missing variable, and explains both](assets/cli-verify.png)

After fixing both, they run `replay`. Faultcap says "reproduced" only when the error, its location
and the exit code all match. Anything less is reported as similar, different or not reproduced.

![Faultcap confirms that the same failure happened](assets/cli-replay.png)

## Install

You need Python 3.11 or newer.

```console
pipx install faultcap
```

`uv tool install faultcap` and `pip install faultcap` work too. Then check the installation:

```console
faultcap doctor
```

See [installation](docs/installation.md) for other ways, checksums and removal.

## How it works

![Workflow from the reporter to a colleague](assets/workflow.svg)

| Command | What it does |
|---|---|
| `faultcap run -- COMMAND` | Runs a command and writes a report if it fails. Keeps the command's exit code |
| `faultcap capture` | Reports on the environment alone, or on a log file with `--log` |
| `faultcap inspect REPORT` | Shows everything in a report |
| `faultcap verify REPORT` | Compares the captured conditions with this machine and explains the differences |
| `faultcap diff FIRST SECOND` | Compares two reports, for example from two CI jobs |
| `faultcap replay REPORT` | Runs the captured command here, after asking, and compares the failures |
| `faultcap export REPORT` | Converts a report to Markdown for an issue, or to JSON |
| `faultcap init`, `config`, `doctor` | Create settings, show them, and check the installation |

The [usage guide](docs/usage.md) has examples for scripts, CI, monorepos and commands that contain a
secret. For the result as Markdown, see this [exported report](examples/report.md), made from the
[demo project](examples/invoice-sync).

## Privacy

- **Known secrets are searched for by value.** Faultcap looks up the values of sensitive variables in
  your environment and `.env` files, and removes them wherever they appear, including URL-encoded and
  Base64 copies. The values are never stored.
- **Unknown secrets are searched for by shape and by label**, such as GitHub and AWS tokens, private
  keys, `password=…`, `Authorization` headers and credentials in URLs.
- **Personal details are replaced**: your home directory, user name, host name and email addresses.
- **Source code and variable values are never collected.** Git details are recorded only if you ask.
- **A last scan runs on the finished report.** If it finds a secret, no file is written.
- **You can see it first.** `--preview` shows the whole report and asks before writing it.

What it cannot do: recognise a secret that has no label, no known shape and no copy in your
environment. Read [privacy](docs/privacy.md) for the exact rules and limits.

Received reports are treated as hostile. They are checked in memory and never unpacked to disk.
Nothing in them runs unless you confirm the exact command. See the [threat model](docs/security.md).

## Supported systems

| System | How it is checked |
|---|---|
| Linux x86-64 | Full test suite in CI, Python 3.11 to 3.14 |
| Windows 11, Windows Server 2025 | Full test suite by hand and in CI, Python 3.11 and 3.14 |
| macOS on Apple Silicon | Full test suite in CI, Python 3.11 and 3.14 |
| macOS on Intel | Full test suite in CI, Python 3.13 |
| Windows 10, Linux on Arm | Expected to work, **not tested** |

| Project type | What Faultcap understands |
|---|---|
| Python | Interpreter, declared and indirect packages, lock files, tracebacks, pytest results |
| Node.js | Runtime, installed versions of declared packages, lock files, error stacks |
| Rust | `rustc` version when available, Cargo and toolchain files, panics and compiler errors with codes |
| Go | `go` version when available, module files, panics and failed test diagnostics |
| Java and Kotlin | Java runtime version, Maven and Gradle manifests, JVM stack traces and nested causes |
| Git | Commit, branch and number of changed files. Off by default |
| Docker | Client version and whether the command ran in a container. Docker is optional |
| Anything else | The command, its output, the system, and the last lines of the error |

## Similar tools

- [BugProof](https://github.com/sidinsearch/BugProof) packs a snapshot of your source code and replays
  it in a sandbox. Choose it when the recipient has no access to the code and you may share it.
- [bugsafe](https://github.com/matbmeijer/bugsafe) makes redacted crash bundles for Python.
- [Scope](https://github.com/oscope-dev/scope) runs team-defined checks and fixes for development
  machines.

Faultcap assumes that both people can already get the code. It never packs source code, and
concentrates on explaining why a failure does or does not carry over.

## Documentation

[Installation](docs/installation.md) ·
[Usage](docs/usage.md) ·
[Configuration](docs/configuration.md) ·
[Privacy](docs/privacy.md) ·
[Security](docs/security.md) ·
[Capsule format](docs/capsule-format.md) ·
[Architecture](docs/architecture.md) ·
[Troubleshooting](docs/troubleshooting.md)

## Roadmap

Next: recognise failures from more ecosystems. The
[issue tracker](https://github.com/wolf32b/faultcap/issues) has the
details, and [PROJECT_STATUS.md](PROJECT_STATUS.md) lists what is done and what is missing.

## Contributing

Bug reports, redaction misses and new ecosystems are all welcome. [CONTRIBUTING.md](CONTRIBUTING.md)
explains the setup, which takes about five minutes. Please report missed secrets
[privately](SECURITY.md).

## Creator & Project Leadership

Faultcap was founded and created by **Kareem** ([@wolf32b](https://github.com/wolf32b)), who conceived
the original idea, sets the product direction, makes the key architecture decisions and leads
development. Versions 0.1.0 to 0.1.2 were written with Claude Code, an AI coding assistant, from Kareem's
specification, apart from the contributions of others.
[AUTHORS.md](AUTHORS.md) has the details and credits.

## License

Copyright (c) 2026 Kareem. Contributors keep the copyright in their own work.

Available under the [Apache License 2.0](LICENSE).
