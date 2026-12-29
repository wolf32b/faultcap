# Contributing

Thank you for helping. Small fixes can go straight to a pull request. For anything larger, please open
an issue first, so that nobody writes code that does not fit.

## Setup

You need Python 3.11 or newer, Git and pip 25.1 or newer.

```console
git clone https://github.com/wolf32b/faultcap
cd faultcap
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
python -m pip install -e . --group dev
pytest -n auto
```

Node.js is optional. One test is skipped without it.

## Before you open a pull request

```console
ruff format .
ruff check .
mypy
pytest -n auto
python scripts/generate_schema.py   # only after changing schema.py
```

CI runs the same checks on Linux, Windows and macOS.

## What we look for

- **A test that fails without your change.** For parsers and redaction rules, use realistic output.
- **No real secrets, and nothing shaped like one, in files.** Build such strings at run time, as
  `tests/unit/test_redaction.py` does. Otherwise secret scanners block the push.
- **Collect less.** If a report should contain something new, explain in the issue which failures it
  helps with, and add it to [docs/privacy.md](docs/privacy.md).
- **Honest wording.** Faultcap says "reproduced" only when it has seen the same failure.
- **Few dependencies.** Every new one needs a strong reason.

[docs/architecture.md](docs/architecture.md) explains the structure and how to add an ecosystem.

## Good places to start

Look for the [`good first issue`](https://github.com/wolf32b/faultcap/labels/good%20first%20issue)
label. New failure parsers and token shapes are small, self-contained and useful.

## Screenshots

`python scripts/make_screenshots.py DIRECTORY` runs the real program on the demo project and writes SVG
files. Pick a directory without a personal name in its path. Please never edit a screenshot by hand.

## Releases, for maintainers

1. Update the version in `src/faultcap/__init__.py`, `CHANGELOG.md`, and the download links in
   `README.md` and `docs/installation.md`.
2. Merge, wait for CI, then push a tag such as `v0.2.0`.
3. The release workflow tests again, builds, and creates the GitHub release from the changelog.

To publish on PyPI as well, do this once:

1. On PyPI, open [Publishing](https://pypi.org/manage/account/publishing/) and add a pending GitHub
   publisher: project `faultcap`, owner `wolf32b`, repository `faultcap`, workflow `release.yml`,
   environment `pypi`. This does not reserve the name, so release soon afterwards.
2. Set the repository variable `PUBLISH_TO_PYPI` to `true`.
3. In the next release, change the installation instructions in `README.md` and
   `docs/installation.md` to `pipx install faultcap`.

The links on the PyPI page point to the tag of the release, so they work once the tag is pushed.

## Leadership and credit

[Kareem](https://github.com/wolf32b) created Faultcap and decides on its direction. Contributors keep
the copyright in their work and are credited in [AUTHORS.md](AUTHORS.md).

By contributing, you agree that your work is licensed under the [Apache License 2.0](LICENSE).
