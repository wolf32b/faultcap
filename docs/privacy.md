# Privacy

Faultcap writes a local file and does nothing else with it. It makes no network connections, has no
telemetry and keeps no history.

**Read a report before you share it.** The rules below catch the usual cases. They cannot understand
what your program printed.

## What a report contains

| Data | Collected |
|---|---|
| Command, working directory within the project, exit code, duration | With `run` |
| Standard output and error, up to 256 kB each | With `run`, or a log you attach |
| Operating system, version, architecture, C library, whether it is a container | Always |
| Runtime versions, and names and versions of the project's packages | Always, for detected ecosystems |
| Names and SHA-256 digests of manifests such as `pyproject.toml` | Always, for detected ecosystems |
| Whether listed environment variables are set | Always, for the [known names](configuration.md#environment) |
| Values of environment variables | Only those you list |
| Commit, branch, number of changed files | Only with `--git` or `collect.git` |

For Rust, Faultcap records the names and digests of `Cargo.toml`, `Cargo.lock`, `rust-toolchain.toml`
and `rust-toolchain` in the project root when present. It skips the compiler version check when a
toolchain file is present in the working directory or a parent. It does not run Cargo or list crates.

For Go, Faultcap records the names and digests of `go.mod` and `go.sum` in the project root when
present. It queries only `go version` with automatic toolchain downloads disabled. It does not list
modules or download dependencies.

For Java and Kotlin, Faultcap records the installed Java version and names and digests of
`pom.xml`, `build.gradle`, `build.gradle.kts` and `gradle.lockfile` in the project root when present.
It does not run Maven or Gradle, list JVM dependencies or pass extra JVM options to the version probe.

It never contains source files, diffs, names of changed files, the Git remote, the names of other
environment variables, your IP address or a hardware identifier. A traceback does quote the source
lines it passes through.

Package names can reveal internal projects. Hide them with `privacy.exclude_packages`.

## What is removed

In this order, from the output, arguments, note, branch name and listed values:

1. **Terminal sequences and invisible characters**, which could hide a secret from the next steps.
2. **Known values.** The value of every variable whose name looks sensitive (`…_TOKEN`, `…PASSWORD…`,
   `…_KEY`, `DSN` and so on), from the environment and from `.env` files in the project root and the
   current directory. Also their URL-encoded, HTML, Base64, JSON and Python forms. Values shorter than six
   characters are skipped, because they would match ordinary text.
3. **Your own rules.**
4. **Known shapes**: private keys, JSON Web Tokens, webhook addresses, and tokens of AWS, GitHub,
   GitLab, Slack, Google, Stripe, OpenAI, Anthropic, Hugging Face, npm, PyPI, SendGrid and DigitalOcean.
5. **Known places**: `Authorization` and `Cookie` headers, credentials and signatures in URLs, and
   values assigned to names such as `password`, `secret`, `token` or `api_key`, including those in
   YAML blocks, XML elements and name and value pairs.
6. **Email addresses.**
7. **Personal paths and names.** The project, temporary and home directories become `<project>`,
   `<tmp>` and `~`. Other accounts' home directories, your user name and host name become `<user>` and
   `<host>`. Common account names such as `root` stay.

Each secret becomes a placeholder such as `<redacted:github-token#1>`. Equal secrets get the same
number, so a reader can see that a value was reused. The number reveals nothing about the value.

The finished report is then searched again for known values, custom rules and known shapes. If anything is found,
Faultcap stops with exit code 7 and writes nothing.

When output is too long, Faultcap drops whole lines from the middle. A line is never cut, because
half a token no longer looks like one.

## What can be missed

- A secret with no label and no known shape, which is not in your environment or `.env` files.
- An unquoted secret that contains spaces. After `password: correct horse`, `horse` remains.
- Short options such as `mysql -pSECRET`. Long options such as `--password SECRET` are recognised.
- Secrets that a program compressed, encrypted, split over lines or encoded in an unusual way.
- Personal data other than the items above, such as customer names, addresses or phone numbers.

If you find a realistic case that should have been caught, please [report it privately](../SECURITY.md).

## What can be removed by mistake

Text that looks like an assignment to a secret, such as `token: unexpected`, loses its value. If a
local password is an ordinary word such as `postgres`, that word disappears from the output. Turn off
one rule with `disabled_rules`, for example `["assignment"]`.
