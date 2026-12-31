# Configuration

Faultcap works without configuration. To change something for a whole project, run `faultcap init`
in its root and commit the resulting `faultcap.toml`. `faultcap config` shows the settings in effect.

The project root is the nearest parent directory with a `faultcap.toml`, `.git`, `pyproject.toml`,
`package.json`, `setup.py`, `requirements.txt`, `go.mod`, `pom.xml`, `build.gradle`, `build.gradle.kts` or
`gradle.lockfile`. In a monorepo, a `faultcap.toml` in a package makes that package the root.

## `[collect]`

| Setting | Default | Effect |
|---|---|---|
| `git` | `false` | Records commit, branch and number of changed files. `--git` and `--no-git` override it |
| `dependencies` | `"project"` | `"project"`: declared packages and what they pull in. `"all"`: everything installed. `"none"` |
| `max_output_kb` | `256` | Kept per stream, from 1 to 2048. Longer output keeps its beginning and end |

If a Python project declares no dependencies, `"project"` lists everything installed. For Node.js,
only declared packages are listed, whatever the setting.

## `[environment]`

| Setting | Default | Effect |
|---|---|---|
| `include` | `[]` | Names of variables that matter to this project. Only whether they are set is recorded |
| `include_values` | `[]` | Variables whose value is recorded too, after redaction |

Listing the variables your program needs is the most useful thing you can configure. `verify` then
tells a colleague that `DATABASE_URL` was set where it failed and is missing on their machine.

Faultcap also notes whether some common variables are set, such as `CI`, `LANG`, `NODE_ENV` and
`PYTHONPATH`. It never records the names of any others.

## `[privacy]`

| Setting | Default | Effect |
|---|---|---|
| `preview` | `false` | Always show the report and ask before writing it |
| `scan_dotenv` | `true` | Read `.env` files to learn which values to remove |
| `disabled_rules` | `[]` | Built-in rules to turn off. Reports name the disabled rules |
| `exclude_packages` | `[]` | Package name patterns to leave out, such as `"acme-*"` |
| `exclude_files` | `[]` | More file name patterns that `--log` must refuse |

`faultcap config --rules` lists every rule:

![The built-in redaction rules](../assets/cli-rules.png)

## Your own rules

```toml
[[privacy.rules]]
name = "employee-id"
pattern = 'EMP-\d{6}'
```

Patterns use Python syntax. The whole match is replaced, or only the part in a group named `secret`:

```toml
[[privacy.rules]]
name = "session"
pattern = 'session (?P<secret>\w+) opened'
```

A slow pattern makes Faultcap slow, so avoid nested repetition such as `(a+)+`.
