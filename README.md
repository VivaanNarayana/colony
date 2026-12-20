# Colony

**Shared memory for a team's coding agents.**

When one agent figures out how to run your test suite, the next agent can reuse
that answer. Colony stores the answer and its sources together as a *trail*.
If a cited file changes, Colony can flag the trail as stale.

[Install](#installation) · [Try the demo](#try-the-demo) · [Set up a team](#guided-installation-and-onboarding) · [Reference](docs/reference.md)

## How it works

1. **Ask** a question through the CLI or an MCP client before digging through the repository.
2. **Check** the cited files before relying on a match. A miss returns `hit: false`.
3. **Share** a new finding with `push`. Colony records fingerprints of the files you cite so other agents can check what changed.

A FastAPI server handles retrieval locally. You don't need a model API key.
The first download is about 160 MB. For [offline use](docs/reference.md#diagnostics-and-offline-models),
fetch the models before disconnecting.

## Installation

Use Python 3.11–3.13 with SQLite extension support. From the Colony checkout,
create a virtual environment and activate it.

```sh
python -m venv .venv
```

| Shell | Activation command |
| --- | --- |
| Bash or Zsh | `. .venv/bin/activate` |
| Windows PowerShell | `.venv\Scripts\Activate.ps1` |

Build and install the wheel, then check the environment.

```sh
python -m pip wheel --no-deps --wheel-dir dist .
python -m pip install dist/colony_memory-0.1.0-py3-none-any.whl
colony doctor --role server
```

See the [installation guide](INSTALL.md) for platform-specific commands and package verification.

## Try the demo

Watch two agents share a finding in a temporary repository. The demo changes
the cited file and checks that Colony flags the original answer as stale.

Replace the example paths with absolute paths under a private directory you own.
Use a new directory for `new-demo`. On Windows, use paths such as `C:\private\new-demo`.

```sh
colony models fetch --dir /absolute/private/models
colony demo --workspace /absolute/private/new-demo --models /absolute/private/models --cleanup
```

The demo stops its server when it finishes. On success, `--cleanup` removes the
demo workspace and leaves the models available. If a check fails, the workspace
remains available for [inspection](docs/reference.md#first-shared-memory-hit).

## Guided installation and onboarding

Choose one path below. Keep credentials outside your repository. Use an existing
project and a separate private directory with an existing parent. Preview either
setup with `--dry-run` to check the paths without writing credentials or contacting a server.

### Start a local team

```sh
colony onboard init --workspace /absolute/private/team --repo /absolute/project --ns team --dry-run
colony onboard init --workspace /absolute/private/team --repo /absolute/project --ns team
```

Run the commands printed by setup in order.

1. Run `commands.prepare_models` to prepare the local models.
2. Start `commands.serve_foreground` and leave that terminal open.
3. In a second terminal, activate the same environment and run `commands.check_client`.

Agent A can publish and read trails. Agent B can only read them. Both start
with command-output capture disabled. Keep the issuer private to the administrator.

### Join an existing server

Get a signed invitation and the issuer's public key from your administrator
through separate trusted channels. Treat the invitation as a bearer credential.

```sh
colony onboard join --agent-home /absolute/private/agent-home --keyfile /absolute/invitation.json --issuer /absolute/trusted-issuer.pub
colony --home /absolute/private/agent-home doctor
```

### Connect an agent

For [Codex](docs/reference.md#codex-workflow-setup), add `--configure-codex` to the
setup command. When joining, also supply `--repo /absolute/project --ns team`
with your team's namespace. Start a fresh trusted session to load the connection.
For other clients, follow the [MCP guide](docs/reference.md#agent-integration-mcp).

## Documentation

| Goal | Guide |
| --- | --- |
| Publish and query a sample trail | [Manual developer setup](docs/reference.md#manual-developer-setup) |
| Check whether an answer still applies | [Evidence and freshness](docs/reference.md#evidence-and-freshness) · [Git branches and commits](docs/reference.md#git-branch-and-commit-awareness) |
| Fix a misleading answer | [Corrections and feedback](docs/reference.md#memory-correction-and-feedback) |
| Review what gets stored | [Capture and privacy](docs/reference.md#capture-and-privacy) · [Hosting and limits](docs/reference.md#retrieval-hosting-and-limits) |
| Recover from interrupted setup | [Onboarding and recovery](docs/reference.md#guided-installation-and-onboarding) |
| Run tests and benchmarks | [Verification and evaluation](docs/reference.md#verification-and-evaluation) |

## License

Copyright © 2026 VivaanNarayana. All rights reserved. Use or redistribution
of this version requires separate written permission, subject to applicable
law and the third-party notices described in the [license](LICENSE).
