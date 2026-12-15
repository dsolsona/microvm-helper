# microvm

Persistent Firecracker development workers with a reusable dependency base and
independent copies of your code. Each repo supplies a small `.microvm.d/` profile.
Docker, Codex, Stencil Tern and host login transfer are optional.

Use it to prepare a development environment once, then create named workers for
manual work or coding agents. The command runs locally and uses Python's standard
library and host Linux tools; there are no Python package dependencies.
It requires x86_64 Linux with KVM and reflink-capable storage; see the
[host requirements](#host-storage-and-network-requirements) before starting.

## How it works

A **seed** is the VM used to prepare dependencies. A **base** is a stopped,
sanitized copy of its disk. A **worker** is a separate VM with its own writable
copy of that base and a fresh snapshot of your source code.

```mermaid
flowchart LR
    Profile["Repo profile + guest hooks"] --> Seed["Seed VM: install dependencies"]
    Seed -->|stop, copy, sanitize| Base["Reusable base disk"]
    Base -->|copy-on-write clone| A["Worker A"]
    Base -->|copy-on-write clone| B["Worker B"]
    Code["Current local Git checkout"] -->|independent snapshot over SSH| A
    Code -->|independent snapshot over SSH| B
```

1. **Describe the environment.** `microvm` finds your Git checkout and reads
   `.microvm.d/config.toml`. It validates packages, optional tools, additional
   repositories, resource limits and hook paths. Linked worktrees share the same
   environment base. Different repos with equivalent definitions share it too;
   each invocation copies its own checkout's files.
2. **Prepare the base with `microvm base`.** A matching cached image is reused.
   On a cache miss, the host downloads checksum-verified
   Firecracker, kernel and Ubuntu filesystem assets, creates a 20 GiB sparse ext4
   disk by default and boots a seed through Firecracker's jailer. Over authenticated
   SSH, it installs the
   guest tools and configured packages, copies your code and runs `hooks.base`.
   This is where you build Docker images or download reusable dependencies.
3. **Seal the stopped disk.** The seed shuts down cleanly. The launcher copies its
   disk, removes homes, temporary files, logs and machine identities from the copy,
   then publishes it under its environment fingerprint. The seed stays available for
   inspection. Publication is atomic: a failed rebuild leaves the previous base
   selected. No host account logins are transferred to a newly created seed.
4. **Create a worker with `microvm run`.** The launcher checks that the base matches
   the current dependency definition, then clones its disk using a filesystem
   reflink. Each worker gets fresh SSH keys, machine identity, hostname, network
   allocation and writable disk. Disk blocks are shared until changed; writes in
   one worker do not change the base or another worker. Each clone boots its own
   kernel normally.
5. **Copy code and attach.** A Git bundle and file archive transfer the selected
   checkout, including dirty files, into a separate guest Git database. Optional
   host logins are transferred after cloning, followed by `hooks.setup`. `run`
   opens an SSH shell by default, Codex in tmux when enabled, or Codex in native
   Tern when both tools are enabled. Existing workers retain their original files
   and settings when reused.
6. **Keep or retrieve the work.** Disconnecting leaves the worker running.
   `stop` preserves its disk for a later `start`. `collect` retrieves commits and
   uncommitted changes for review; it never applies them to your local checkout.
   Only an explicit `delete NAME` removes a worker's disk and credentials.

The host owns the Firecracker process, jail, disk files, TAP interface and firewall
rules. Your compilers, package managers, Docker daemon and application processes
run inside the guest, which has its own Linux kernel. The tool does not mount your
host checkout or forward your host Docker socket. A worker is a full development
machine: guest `dev` has sudo, and its disk changes persist until deletion.

## Install and first use

Install [uv](https://docs.astral.sh/uv/getting-started/installation/), then run
this from a downloaded or cloned copy of the project:

```sh
uv tool install .
microvm --help
microvm check               # read-only host prerequisite check

cd /path/to/your-project
microvm init                # writes .microvm.d/config.toml; never overwrites it
# Edit that file; defaults create an SSH guest without optional tools/logins.
microvm base                # reuse matching environment, or build it once
microvm run                 # clone a worker, boot it, open its guest shell
```

Use `microvm --help` for the workflow and command list. Every command supports
`-h` and `--help`, and `microvm help COMMAND` shows the same command-specific
usage, options and examples. Help works outside a repository and does not read
profiles, create VM state or request sudo:

```sh
microvm run --help
microvm help base
```

You can also point uv at the checkout from anywhere:

```sh
uv tool install /path/to/microvm-helper
```

uv installs the `microvm` command in an isolated tool environment. The package
requires Python 3.11 or later; uv can download a compatible interpreter when
needed. There are no runtime Python package dependencies. The build backend,
`uv_build`, is needed only to build the package. Host Linux/KVM and system utility
requirements still apply.

If `microvm` is not found after installation, run `uv tool update-shell` and
restart your shell. A normal installation copies the package and its Bash/Tern
helpers into uv's tool environment; the source checkout can be moved or removed.

To install directly from GitHub once the project has a repository URL, replace
`OWNER/REPO` with that repository:

```sh
uv tool install git+https://github.com/OWNER/REPO.git
# Pin a release tag or commit when reproducibility matters:
uv tool install git+https://github.com/OWNER/REPO.git@v0.1.0
```

For development, use an editable installation; source edits take effect without
reinstalling, and the checkout must stay in place:

```sh
uv tool install --editable /path/to/microvm-helper
```

Refresh a normal installation from an updated local checkout, or uninstall it:

```sh
uv tool install --reinstall /path/to/microvm-helper
uv tool uninstall microvm-helper
```

Uninstalling the command preserves VM state. Stop and collect any running workers
before removing the tool; deleting workers remains an explicit lifecycle action.
The source launcher (`./microvm`) and optional symlink installer (`./install.sh`)
remain available with Python 3.11+ on PATH. A symlink installation requires keeping
its checkout in place. When switching from `install.sh` to uv, remove the old
`microvm` symlink first if it points at this checkout; uv preserves existing
commands rather than replacing them silently.

`base`, `setup` and `run` print a random name when omitted, such as `fuzzy-tiger`.
Use explicit names when convenient: `microvm run worker-one`. Other worker actions
require a name. `microvm setup NAME` prepares without opening a terminal.
`run` prints the worker name before preparation, confirms when it is running and
shows shell/Codex reconnection and stop commands before attaching. If its matching
base is missing, it exits before creating or starting a VM and prints the exact
base command to run. A later preparation failure preserves the worker and shows
how to inspect its status.

## Per-repo configuration

The complete, commented template comes from `microvm init`. A profile can be as
small as:

```toml
packages = ["python3-venv", "python3-pip"]
```

For a Docker/Codex/Tern workflow:

```toml
docker = true
codex = true
tern = true
codex_auth = true
github_auth = true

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

Place top-level options before tables; TOML table headers apply to subsequent
keys. Unknown keys, invalid package names, unsafe paths and inconsistent options
fail before VM creation. `microvm config` validates and shows resolved settings.
The profile is data: the host never sources it as a shell script.

| Setting | Default | Meaning |
| --- | --- | --- |
| `packages` | `[]` | Additional Ubuntu apt package names |
| `docker` | `false` | Docker Engine, Compose and buildx **inside** the guest |
| `codex` | `false` | Pinned Codex runtime; `run` starts it in tmux or Tern |
| `tern` | `false` | Native guest Stencil Tern and automatic laptop attachment; requires Codex |
| `codex_auth` | `false` | Copy the host's file-based Codex login once; requires Codex |
| `github_auth` | `false` | Install `gh`, copy its host GitHub login and configure HTTPS Git |
| `dependencies` | `[]` | Legacy setting, accepted but ignored; repo files never invalidate a base |
| `repositories` | `{}` | Extra local Git checkouts, relative to this repo or absolute |
| `hooks.base` | absent | Guest script relative to `.microvm.d/`, run during each base build |
| `hooks.setup` | absent | Guest script relative to `.microvm.d/`, run during worker setup |
| `vm.cpus` | `2` | 1–32 vCPUs |
| `vm.memory_mib` | `4096` | 2,048–65,536 MiB |
| `vm.disk_gib` | `20` | 16–1,024 GiB sparse disk for a new base |

`VM_CPUS`, `VM_MEMORY_MIB` and `VM_DISK_GIB` override resource defaults. Clones
inherit the base's disk size; an explicit disk override must match it. New workers
use the configured CPU/memory values. Disk capacity is part of the shared base key;
CPU and RAM sizing do not create extra base definitions. Existing disks and VM
settings are preserved. If an older `microvm init` wrote `disk_gib = 80` into your
profile, change it to `20` before building a new 20 GiB base. Disks are sparse: the
capacity is an upper limit, not space reserved in full at creation.

No config file is required for a plain guest. Each source must be a local Git
checkout with a commit. Repo names use lowercase letters, digits and hyphens;
`workspace` is reserved. Git submodules and Git LFS materialization are not managed.

## Guest hooks and code layout

Hook scripts are streamed over SSH to a guest shell; they are never executed by
the host. Both run as `dev` inside the guest, with passwordless guest sudo. The
working directory and environment are:

```text
MICROVM_WORKSPACE=/home/dev/workspace/.worktrees/codex
MICROVM_REPOS=/home/dev/repos
```

The primary repository is `/home/dev/workspace`. An additional `shared` checkout
lives at `/home/dev/repos/shared`, with its task worktree at `.worktrees/codex`.
Each has independent Git history and a fresh `codex/WORKER` branch. Tracked edits,
deletions and non-ignored new files are copied; ignored files are excluded.
Later host changes never synchronize over guest edits. The host Git database,
filesystem and Docker socket are never mounted into a guest.

For example, with `python3-venv` in `packages`, `.microvm.d/base.sh` could install
reusable Python dependencies. Register `base = "base.sh"` under `[hooks]`:

```sh
#!/usr/bin/env bash
set -euo pipefail
sudo python3 -m venv /opt/project-venv
sudo /opt/project-venv/bin/pip install -r requirements.txt
```

The hook runs from the task worktree, so `requirements.txt` is your copied project
file. For a convenient per-worker `.venv`, register `setup = "setup.sh"` under
`[hooks]` and create `.microvm.d/setup.sh`:

```sh
#!/usr/bin/env bash
set -euo pipefail
test -e .venv || ln -s /opt/project-venv .venv
```

A typical repository layout is:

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
retry after a failed setup; completed setup is not rerun on ordinary start/run.
Setup retries skip completed repository copies and preserve their original source
snapshots. An unfinished guest checkout is preserved for inspection rather than
overwritten.

Base hooks must remove every Docker container before sealing and keep only
dependency cache volumes. The launcher lists retained volumes. Hooks are trusted
project code: do not run profiles from repositories you do not trust, and never
put secrets in hooks or reusable caches. Base seeds receive no host logins.
Homes are deleted from a copied filesystem; raw disks and build caches do not
provide forensic credential erasure.

### Sharing bases between repositories

Bases are cached by environment settings, independently of repository path or
Git identity. Ten repos with matching packages, tools and disk capacity can reuse
one prepared image. A repo may also reuse that image
after being moved to another directory.

The fingerprint includes:

- Apt package names, normalized as a set, and optional Docker/Codex/Tern runtimes.
- Optional GitHub CLI installation (`github_auth` also installs `gh`).
- Effective disk capacity, including a `VM_DISK_GIB` override.

Repository files, lockfiles, Git history, hook contents and helper recipe updates
never invalidate a prepared base. You decide when it is old: `microvm base
--rebuild` explicitly refreshes its packages and prepared caches. Legacy
`dependencies` lists are accepted but no longer used for base selection.
Every new worker receives the invoking checkout's current files after cloning
the base; changing host files later does not synchronize an existing worker.
Use `hooks.setup` for repository-specific preparation that must run on each new
worker, including installing dependencies from its current lockfiles. A base
hook only runs when you explicitly build or rebuild a base.

Existing shared bases with the older source-dependent identity are reused using
their saved worker profiles to verify packages, tools and actual disk capacity.
The launcher creates a reflinked generation under the stable environment key;
it does not boot a seed, reinstall packages or change the original base disk.

`microvm base` reports and reuses an existing complete match without starting a
seed. A miss builds a new definition. Each worker still gets its own writable
disk, machine identity, source snapshot and optional credentials.

Inspect cached bases without starting a VM:

```sh
microvm bases                         # all shared generations; no repo needed
microvm base info                     # current generation for this checkout, as JSON
microvm base info --repo /path/to/repo
```

New generations include a `manifest.json` recording their definition, UTC build
time, originating seed, requested packages, enabled tools and disk capacity.
Inspection also reports the generation path and allocated bytes. The list shows
known repository names in `REPOS` (multiple repos may share a base). Seed names
are build details available in `base info`. The list marks
generations as current, retained or incomplete; older bases remain usable and
show unknown build metadata. The list uses 12-character definition prefixes,
UTC timestamps and readable disk sizes; `base info` retains the full definition
and exact byte counts. Allocated bytes include shared reflink blocks, so
they are not a measure of reclaimable space. These commands do not delete images.
`info` is reserved by `microvm base` for inspection rather than seed selection.

## Lifecycle, Codex and results

```sh
microvm list
microvm list --long          # full paths, disk, base, stage and UTC timestamps
microvm status worker-one
microvm ssh worker-one
microvm stop worker-one      # clean shutdown; preserve disk and credentials
microvm start worker-one
microvm collect worker-one   # retrieve all repositories; apply nothing locally
microvm delete worker-one    # permanently delete this worker; explicit name required

# When codex = true:
microvm run api              # open interactive Codex without an initial task
microvm run api --prompt 'Investigate this failure'
cat task.txt | microvm run ui --prompt -
microvm codex api            # reconnect without replaying the initial task
```

`list` reads saved host state and shows the repository, configured CPU/RAM and
terminal type without contacting guests. `--long` adds the full repository path,
allocated root disk size, base definition prefix, preparation stage and UTC
creation/last-start timestamps. Existing workers have unknown timestamps until
new starts are recorded; creation times are recorded only for new workers.
Allocated disk size includes shared reflink blocks and is not reclaimable space.
Missing or invalid profile/VM metadata appears as unknown.

With Codex enabled, `run` opens interactive Codex. An optional `--prompt` supplies
an initial task and must be nonempty; `--prompt -` reads stdin and supports
terminal editing. Codex runs with full guest access and no approval
prompts. With Tern disabled it runs in guest tmux.
Closing the terminal preserves its process; stopping the VM ends guest processes.
After stopping the VM or rebooting the laptop, `microvm codex NAME` boots the
worker and resumes its latest saved Codex conversation for the task workspace.
It starts fresh when there is no saved conversation. This also applies to
`microvm run NAME` and restored Tern panes. An explicit `--prompt` starts a fresh
conversation when no session is running; it is never replayed on reconnection.
Conversation recovery preserves saved history; interrupted commands and tasks
do not automatically continue running.
With Tern enabled, a failed laptop connection leaves the worker and task intact;
retry using `microvm codex NAME`.
The Tern session uses the worker's name. Reconnecting also renames an older
`codex` session in place, preserving its running task.

Collect only after closing guest tasks. Collection refuses active tmux/Tern or
unknown session state. It writes a private results directory in the worker's
state, containing one subdirectory per repo (`workspace` and each extra repo).
Each contains `repo.bundle`, `changes.patch`, `untracked.tar.gz`, `status.txt`,
`head.txt` and the original `base.txt`. Review before applying or extracting results.

Use `microvm base --rebuild` to refresh a matching environment from a fresh seed,
for example to update apt packages without changing the package list. It atomically
replaces that definition's current generation; existing workers and previous
generations stay unchanged. A failed rebuild leaves the previous base selected.
`microvm base NAME` explicitly adopts and seals a matching prepared seed, refusing
active tasks or mismatched definitions. Retained generations, stopped seeds and
collected results need explicit manual cleanup when no longer needed. Interrupted
preparation is preserved for diagnosis rather than overwritten. A partial worker
can resume only with the image definition recorded at creation; a mismatch is
refused. Legacy partial workers without that record require a new worker name;
already-ready legacy workers continue to start and reconnect normally.

Older versions kept bases under `projects/<repo-id>/`. Those bases and existing
worker disks remain on disk. Run `microvm base` once to build a shared generation
using the new fingerprint; old images are not automatically relabeled or shrunk.

Worker names are global across repos. Existing worker actions use the profile
stored at creation, so edits to another repo's configuration cannot change their
terminal backend or collection layout. Use a new worker to adopt changed settings.
Linked worktrees also share matching bases and copy the invoking checkout's actual files.
`--repo /path/to/checkout` selects the source explicitly for `base`, `setup` or `run`.

## Host, storage and network requirements

- x86_64 Linux, usable `/dev/kvm` and `/dev/net/tun`, cgroup v2, IPv4 forwarding
  already enabled, and sudo access for jailer, loop mounts and owned networking.
- uv for the recommended installation; it manages the host Python 3.11+ runtime.
- Bash, Git, OpenSSH, curl, coreutils, util-linux, squashfs-tools,
  e2fsprogs, iproute2, iptables and ip6tables. `microvm check` checks the actual tools.
- A reflink-capable filesystem such as Btrfs or reflink-enabled XFS for the state
  pool. Clones use `cp --reflink=always` and fail instead of silently making full copies.
- Enough RAM for all running guests and disk for sparse images, dependencies and
  build caches. Host Docker is not required.
- For `tern = true`, Stencil Tern installed on the laptop's PATH. Its executable
  is copied privately into the guest. The integration targets Tern 0.9.16.

`microvm check` prints a per-item checklist for the platform, required commands,
KVM access, TUN, cgroup v2 and IPv4 forwarding. A check mark means a requirement
passed; a cross identifies a failure. It reports all failures before returning a
nonzero status. It creates no persistent VM state and does not prompt for sudo.
Other commands keep prerequisite checks quiet on success and show only failures.
Reflink support is verified during disk cloning, not assumed from the checklist.

State defaults to `${XDG_STATE_HOME:-~/.local/state}/microvm`, outside every source
repo. `MICROVM_STATE_DIR` may select another canonical absolute private directory
without symlinks, double quotes or newlines. Use one pool per host: separate pools
do not coordinate network slots. The shared pool keeps downloads, global worker
reservations and shared environment bases. A base's identity comes from its build
fingerprint; source paths do not distinguish images. Worker lifecycle and collection
remain available without the original source checkout.

The on-disk state separates shared assets, prepared bases and individual workers:

```text
~/.local/state/microvm/
├── downloads/                        # verified kernel, VMM and filesystem assets
├── bases/<environment-fingerprint>/
│   ├── base-image -> base-images/... # current complete base generation
│   └── base-images/                  # retained immutable generations
└── instances/<worker-name>/
    ├── profile.json                  # settings saved when the worker was created
    ├── created-at                    # UTC creation time (new workers)
    ├── last-started-at               # UTC time of the latest VM launch
    ├── image-definition.sha256       # origin definition for safe setup retries
    ├── network-slot                  # reserved address/interface allocation
    ├── ssh_config                    # worker-specific key and host verification
    ├── jailer/                       # guest disk, VM configuration and VMM files
    ├── snapshots/                    # source bundles and archives sent to the guest
    └── results.*/                    # explicit collections, one folder per repo
```

Keep this directory private: worker disks and snapshots can contain source code
and credentials. The command uses filesystem locks to serialize each worker's
lifecycle, network reservations and builds of each shared base definition. Different
workers can run at the same time without sharing writable guest filesystems.

Networking uses owned TAPs `mvfcN`, firewall chains `MVFC_N` and separate /30
subnets in `192.168.224.0/20`, supporting 1,023 reserved workers.
Route overlaps are refused. Guests may reach the public internet but cannot
initiate connections to the host or common private/special IPv4 destinations.
IPv6 is disabled and blocked at the host TAP. The launcher never changes global
forwarding settings or firewall policy. Other host-routed public or special LAN
ranges require your own host policy; this is a development tool, not a hosted
sandbox service.

Firecracker 1.18.0, Ubuntu 24.04 seed, Linux 6.18.56 and Codex 0.167.0 use
pinned download URLs and SHA-256 checks. Apt packages use current signed
Ubuntu/Docker repositories.

## Credentials and Tern

Login transfer is opt-in. `codex_auth` copies `${CODEX_HOME:-~/.codex}/auth.json`
once through authenticated SSH, leaving refreshed worker credentials alone.
Without it, log in inside the guest. Concurrent copied logins can require a fresh
login after token rotation. `github_auth` sends the host `gh` token over encrypted
stdin; no token is placed in argv or printed. It inherits the host token's scope.
Git author settings and a credential-free GitHub HTTPS origin are copied. Other
origin hosts are omitted; configure them inside the guest if needed.

Tern creates a dedicated unencrypted laptop key in `~/.ssh/microvm-firecracker/`
and adds an owned SSH include scoped to `192.168.224.*` through `192.168.239.*`.
It preserves existing SSH configuration and saves a backup before adding the
include. Personal private keys and SSH agents are not forwarded. The guest gets
only the public key; host identity is verified over the launcher's authenticated
SSH channel. Tern uses native UDP 8376 with relays disabled. Worker deletion
removes its local Tern registration, while retaining the shared laptop key.
Plain SSH/tmux profiles do not touch laptop SSH configuration.

## Examples and verification

The [examples directory](examples) contains repository profiles and guest hooks
you can adapt. Start with `microvm init` for a neutral, commented configuration,
then add only the tools and hooks your project needs.

```sh
make test
```

Tests require uv, Python 3.11+ and the local shell/Git tools. They use standard
Python libraries and cover configuration, hooks/fingerprints, shared allocation,
saved profiles, dirty multi-repo snapshots/results, and Tern keys, trust, session
recovery and failures. The installation test builds a source distribution and
wheel, checks packaged helpers and license notices, then uses private uv tool
and cache directories to install from the wheel, a local checkout and an editable
checkout. It exercises the installed command outside the source tree with a broken
system `python3` on PATH. Host helpers use the installed command's Python;
guest provisioning uses the guest's own Python.
No tests create real VMs, modify your personal SSH configuration or use your logins.
See [docs/verification.md](docs/verification.md) for actual verification and gaps.

Apache-2.0; see [LICENSE](LICENSE) and extraction attribution in [NOTICE](NOTICE).
