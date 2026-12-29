# Usage

## Report a failure

```console
faultcap run -- pytest tests/test_cart.py
```

The command runs as usual, and you see its output as it appears. If it fails, Faultcap writes
`faultcap-DATE-TIME.fcap` in the current directory. If it succeeds, nothing is written.

Useful options, which go before the `--`:

| Option | Effect |
|---|---|
| `-n "Expected 3 items"` | Adds your description |
| `--git` | Records the commit, branch and number of changed files |
| `--preview` | Shows the full report and asks before writing it |
| `-o cart.fcap` | Chooses the file name |
| `--timeout 60` | Stops a command that hangs, and reports that |
| `--always` | Writes a report for a successful command too |

`--git` is worth using whenever the recipient has the repository. Without it, nobody can tell
whether they are looking at the same code.

The command is started directly, not through a shell. Pipes, `&&` and wildcards therefore need an
explicit shell: `faultcap run -- bash -c "make | tee log"`.

## Check it, then share it

```console
faultcap inspect cart.fcap --full
```

Read it as if it were public. Then attach the file, or paste a Markdown version into an issue:

```console
faultcap export cart.fcap -o issue.md
```

GitHub does not accept `.fcap` attachments. Rename the file to `cart.fcap.zip`. Faultcap opens it
under any name.

## Receive a report

Change to your own checkout of the project first, because `verify` and `replay` compare the report
with the directory they run in.

```console
faultcap verify cart.fcap
```

Each condition gets a level:

| Level | Meaning |
|---|---|
| `blocker` | The failure cannot happen here yet, for example because a program is missing |
| `major` | Likely to change the result: another system, runtime release, commit or key package |
| `unknown` | The report or this machine lacks the information |
| `minor` | Different, but rarely important |
| `match` | The same |

A small version difference is raised to `major` if that package appears in the captured stack.

```console
faultcap replay cart.fcap
```

Faultcap shows the command and asks before it runs. The answer is one of:

| Result | Exit code | Meaning |
|---|---|---|
| Reproduced | 0 | Error type, message, location and exit code match |
| Not reproduced | 5 | The command succeeded |
| Similar | 6 | Part of the failure matches. Faultcap says which part |
| Different | 6 | It failed in another way |

Line numbers, times, durations, memory addresses and temporary paths are ignored in the comparison.

## Compare two reports

When something fails in one CI job but not in another, or with a different error, make a report in
each and compare them:

```console
faultcap diff linux.fcap windows.fcap
```

The levels are the same as for `verify`, without `blocker`. Conditions that only one report recorded
are `unknown`, because the other may have been made with other settings. The last line says whether
both reports contain the same failure. Use `faultcap run --always` to get a report from a job that
succeeds. Your own machine is not part of the comparison, so you can run this anywhere.

## When the command contains a secret

The secret is removed from the report, so the captured command cannot run as it is. Supply your own:

```console
faultcap replay deploy.fcap -- ./deploy --token YOUR_TOKEN
```

## Without running a command

```console
faultcap capture --log crash.log       # an error that already happened
some-tool 2>&1 | faultcap capture --log -
faultcap capture                       # only the environment
```

Files that usually hold secrets, such as `.env` or `*.pem`, are refused.

## In CI

`faultcap run` exits with the command's own exit code, so a step still fails when it should.
This GitHub Actions example keeps the report of a failed test run:

```yaml
- run: faultcap run --git -o failure.fcap -- pytest
- uses: actions/upload-artifact@v7
  if: failure()
  with:
    name: failure
    path: failure.fcap
    if-no-files-found: ignore
```

Artifacts of public repositories can be downloaded by anyone who is signed in to GitHub.

## Exit codes

| Code | Meaning |
|---|---|
| the command's | `run` passes it on. A signal becomes 128 plus its number, a timeout becomes 124 |
| 0 | Success |
| 1 | You declined to write a report, or `doctor` found a problem |
| 2 | Wrong options or settings |
| 3 | The report is damaged, unsafe or too new |
| 4 | `verify` found a blocker, or a major difference with `--strict` |
| 5, 6 | See `replay` above |
| 7 | The final scan found a secret, so no report was written |
| 126, 127 | The command cannot be started, or was not found |

If the wrapped command fails and writing the report fails too, you get the command's code.
