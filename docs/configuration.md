# Configuring a project

Run `microvm init` in a Git checkout and edit `.microvm.d/config.toml`.
Run `microvm config` to check the result before building a base. Existing
workers keep their settings. Pick a new worker name to try a changed profile.

```toml
packages = ["python3-venv", "python3-pip"]
```

## Optional tools and hooks

This example assumes both hook scripts exist in `.microvm.d/` and the sibling
`../shared-library` is a Git checkout. Remove the corresponding tables if
you only need the tools. Review [login transfer](security.md) before enabling it.

```toml
docker = true
codex = true
tern = true
codex_auth = false
github_auth = false

[hooks]
base = "base.sh"
setup = "setup.sh"

[repositories]
shared = "../shared-library"

[vm]
cpus = 2
memory_mib = 4096
disk_gib = 20
```

Place top-level options before tables. TOML table headers apply to subsequent
keys. Unknown keys, invalid package names, unsafe paths and inconsistent options
fail before VM creation. `microvm config` validates and shows resolved settings.
The profile is data and the host never sources it as a shell script.

| Setting | Default | Meaning |
| --- | --- | --- |
| `packages` | `[]` | Additional Ubuntu apt package names |
| `docker` | `false` | Docker Engine, Compose and buildx **inside** the guest |
| `codex` | `false` | Pinned Codex runtime. `run` starts it in tmux or Tern |
| `tern` | `false` | Native guest Stencil Tern and automatic laptop attachment. Requires Codex |
| `codex_auth` | `false` | Copy the host's file-based Codex login once. Requires Codex |
| `github_auth` | `false` | Install `gh`, copy its host GitHub login and configure HTTPS Git |
| `agent_proxy.http` | `false` | Request the host HTTP audit gateway |
| `agent_proxy.github` | `false` | Request GitHub App access and stock gh. Conflicts with `github_auth` |
| `dependencies` | `[]` | Legacy setting, accepted but ignored. Repo files never invalidate a base |
| `repositories` | `{}` | Extra local Git checkouts, relative to this repo or absolute |
| `hooks.base` | absent | Guest script relative to `.microvm.d/`, run during each base build |
| `hooks.setup` | absent | Guest script relative to `.microvm.d/`, run during worker setup |
| `vm.cpus` | `2` | 1–32 vCPUs |
| `vm.memory_mib` | `4096` | 2,048–65,536 MiB |
| `vm.disk_gib` | `20` | 16–1,024 GiB sparse disk for a new base |

See [agent-proxy setup and host approval](agent-proxy.md) before requesting
either gateway. An explicit worker name is required for these profiles.

`VM_CPUS`, `VM_MEMORY_MIB` and `VM_DISK_GIB` override resource defaults. Clones
inherit the base's disk size. An explicit disk override must match it. New workers
use the configured CPU/memory values. Disk capacity is part of the shared base key.
CPU and RAM sizing do not create extra base definitions. Existing disks and VM
settings are preserved. If an older `microvm init` wrote `disk_gib = 80` into your
profile, change it to `20` before building a new 20 GiB base. Disks are sparse, so the
capacity is an upper limit, not space reserved in full at creation.

No config file is required for a plain guest. Each source must be a local Git
checkout with a commit. Repo names use lowercase letters, digits and hyphens.
`workspace` is reserved. Git submodules and Git LFS materialization are not managed.

## Guest hooks and code layout

Hook scripts are streamed over SSH to a guest shell. They are never executed by
the host. Both run as `dev` inside the guest, with passwordless guest sudo. The
hooks start in the task worktree with these environment variables.

```text
MICROVM_WORKSPACE=/home/dev/workspace/.worktrees/codex
MICROVM_REPOS=/home/dev/repos
```

The primary repository is `/home/dev/workspace`. An additional `shared` checkout
lives at `/home/dev/repos/shared`, with its task worktree at `.worktrees/codex`.
Each has independent Git history and a fresh `codex/WORKER` branch. Tracked edits,
deletions and non-ignored new files are copied. Ignored files are excluded.
Later host changes never synchronize over guest edits. The host Git database,
filesystem and Docker socket are never mounted into a guest.

For example, with `python3-venv` in `packages`, `.microvm.d/base.sh` could install
reusable Python dependencies. Register `base = "base.sh"` under `[hooks]`.

```sh
#!/usr/bin/env bash
set -euo pipefail
sudo python3 -m venv /opt/project-venv
sudo /opt/project-venv/bin/pip install -r requirements.txt
```

The hook runs from the task worktree, so `requirements.txt` is your copied project
file. For a convenient per-worker `.venv`, register `setup = "setup.sh"` under
`[hooks]` and create `.microvm.d/setup.sh`.

```sh
#!/usr/bin/env bash
set -euo pipefail
test -e .venv || ln -s /opt/project-venv .venv
```

## Example repository layout

```text
your-project/
├── .microvm.d/
│   ├── config.toml
│   ├── base.sh
│   └── setup.sh
├── requirements.txt
└── ...source files...
```

Base sealing removes **all home directories**, temporary files, logs, credentials,
SSH host keys and machine identity from the copied disk. Keep reusable dependencies
in `/opt`, `/usr/local` or Docker cache volumes. Use `setup.sh` for per-worker
virtualenvs, symlinks or generated configuration. A setup hook must tolerate a
retry after a failed setup. Completed setup is not rerun on ordinary start/run.
Setup retries skip completed repository copies and preserve their original source
snapshots. An unfinished guest checkout is preserved for inspection rather than
overwritten.

Base hooks must remove every Docker container before sealing and keep only
dependency cache volumes. The launcher lists retained volumes. Hooks are trusted
project code. Do not run profiles from repositories you do not trust, and never
put secrets in hooks or reusable caches. Base seeds receive no host logins.
Homes are deleted from a copied filesystem. Raw disks and build caches do not
provide forensic credential erasure.

**Shared cache warning.** Two repositories with matching tools, packages and
disk size can share a base even if their hooks differ. Use a setup hook for
project-specific dependencies. See [when to rebuild](shared-bases.md).

Browse [example profiles and hooks](../examples) before adapting one.

[Back to the README](../README.md)
