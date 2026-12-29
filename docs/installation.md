# Installation

Faultcap needs Python 3.11 or newer. It installs as a separate tool, so it does not have to share
an environment with the project you are debugging, or even its Python version.

## Install a release

```console
pipx install faultcap
```

With uv:

```console
uv tool install faultcap
```

`pip install faultcap` works inside any virtual environment.

## Check the download

Each [release on GitHub](https://github.com/wolf32b/faultcap/releases) has the same files and a
`SHA256SUMS` file. Download it next to the wheel and run
`sha256sum --check --ignore-missing SHA256SUMS`, or in PowerShell compare it with
`Get-FileHash faultcap-0.1.2-py3-none-any.whl`.

## Install the development version

```console
pipx install git+https://github.com/wolf32b/faultcap
```

## Check that it works

```console
faultcap doctor
```

This shows the system, the project it detects here and the result of a redaction self-test.

## Remove it

```console
pipx uninstall faultcap
```

Faultcap keeps no files of its own. Only reports you made and any `faultcap.toml` remain.
