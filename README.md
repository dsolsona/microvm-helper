# microvm-helper

Run coding agents in local [Firecracker](https://firecracker-microvm.github.io/)
microVMs. Give one agent a failing test and another a documentation task while
you keep working in the same checkout. Each gets its own Linux machine, Git
branch and writable disk. You decide which changes come back.

With a Codex profile and a prepared base, run these in separate terminals.

```sh
microvm run api --prompt "Fix the failing API tests and commit the fix"
microvm run docs --prompt "Update the API examples and commit the changes"
```

You can also use a plain SSH shell, run Docker inside the guest or work across
several local repositories. No remote VM service or GitHub account is required.

## How it works

```mermaid
flowchart LR
    Base[Prepared Ubuntu base] --> API[api worker]
    Base --> Docs[docs worker]
    Repo[Local Git checkout] -->|snapshot| API
    Repo -->|snapshot| Docs
    API --> Review[Review via Git or local collection]
    Docs --> Review
```

A **base** is a reusable disk image with your tools installed. A **worker**
is a VM cloned from that image. Workers start with a snapshot of your local
files, including uncommitted edits and non-ignored new files. Later edits
stay on the machine where you make them.

## Before you start

You'll need x86-64 Linux with KVM, TUN, cgroup v2, IPv4 forwarding enabled,
sudo and storage that supports reflinks, such as Btrfs or reflink-enabled XFS.
The default worker uses 2 vCPUs, 4 GiB of RAM and a sparse 20 GiB disk.
See [host requirements and storage](docs/installation.md) for details.

**Use a trusted repository.** Workers receive Git history and can access the
public internet. Codex has full access inside the guest and runs without
approval prompts. Check the project hooks and files for secrets first.

## Start your first worker

Install [uv](https://docs.astral.sh/uv/getting-started/installation/), then
install the `microvm` command and check your host.

```sh
uv tool install git+https://github.com/dsolsona/microvm-helper.git
microvm check
```

From a local Git repository with at least one commit, create a profile.

```sh
microvm init
```

The default profile opens a shell over SSH. To launch Codex instead, set
this top-level option in `.microvm.d/config.toml` before any table headings.

```toml
codex = true
```

Validate the profile, prepare the base and start a worker called `api`.

```sh
microvm config
microvm base
microvm run api
```

The first build downloads the guest image and installs your tools. Later
workers reuse the base. If you chose Codex, sign in inside the guest when
prompted. To give another task its own VM, run `microvm run docs` in a
second terminal.

## Come back to a task

In the default Codex session, press **Ctrl+b**, then **d** to detach from
tmux and leave the task running. Use these commands on the host.

| I want to… | Command |
| --- | --- |
| Find my workers | `microvm list` |
| Reconnect to Codex | `microvm codex api` |
| Open a guest shell | `microvm ssh api` |
| Shut down and keep the disk | `microvm stop api` |
| Boot the saved worker | `microvm start api` |

Stopping ends running processes. On reconnection, Codex can resume its saved
conversation. Use a fresh name to pick up new host files or profile changes.

## Get your work back

**Locally**, quit Codex and close guest tmux or Tern sessions. Detaching leaves
the session active. Then run this on the host.

```sh
microvm collect api
```

The command prints a results directory. Its `workspace/` folder contains a
Git bundle, a patch for uncommitted edits and an archive of untracked files.
Your checkout stays untouched. Follow the [review guide](docs/results.md)
to open the commits in a separate worktree and inspect any remaining changes.

**On GitHub**, a worker with permission to push can open a pull request
directly. Host login transfer is off by default. Enabling `github_auth`
copies your **full current GitHub CLI token** into the worker. Read about
[credentials and network access](docs/security.md) before enabling it.

Once you've saved the work elsewhere, `microvm delete api` permanently
removes the worker **including its collected results**.

## Guides

- [Install, update or remove the CLI](docs/installation.md)
- [Configure packages, Docker, extra repositories and hooks](docs/configuration.md)
  or browse [example profiles](examples)
- [Share bases and decide when to rebuild](docs/shared-bases.md)
- [Manage workers and troubleshoot terminal connections](docs/workers.md)
- [Review results locally or open a pull request](docs/results.md)
- [Understand what a worker can access](docs/security.md)

For HTTP auditing or GitHub App access with upstream credentials on the host,
see [sharing an agent-proxy gateway](docs/agent-proxy.md). Each worker needs
explicit host approval.

## Contributing

See the [development guide](docs/development.md) for local setup and tests.
Licensed under [Apache 2.0](LICENSE). See [NOTICE](NOTICE) for attribution.
