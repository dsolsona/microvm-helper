# Installing microvm-helper

- x86_64 Linux, usable `/dev/kvm` and `/dev/net/tun`, cgroup v2, IPv4 forwarding
  already enabled, and sudo access for jailer, loop mounts and owned networking.
- uv for the recommended installation. It manages the host Python 3.11+ runtime.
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
passed. A cross identifies a failure. It reports all failures before returning a
nonzero status. It creates no persistent VM state and does not prompt for sudo.
Other commands keep prerequisite checks quiet on success and show only failures.
Reflink support is verified during disk cloning, not assumed from the checklist.

## Install the CLI

Install [uv](https://docs.astral.sh/uv/getting-started/installation/), then run

```sh
uv tool install git+https://github.com/dsolsona/microvm-helper.git
microvm check
```

Use `microvm --help` for the workflow and command list. Every command supports
`-h` and `--help`, and `microvm help COMMAND` shows the same command-specific
usage, options and examples. Help works outside a repository and does not read
profiles, create VM state or request sudo.

```sh
microvm run --help
microvm help base
```

You can also point uv at the checkout from anywhere.

```sh
uv tool install /path/to/microvm-helper
```

uv installs the `microvm` command in an isolated tool environment. The package
requires Python 3.11 or later. uv can download a compatible interpreter when
needed. There are no runtime Python package dependencies. The build backend,
`uv_build`, is needed only to build the package. Host Linux/KVM and system utility
requirements still apply.

If `microvm` is not found after installation, run `uv tool update-shell` and
restart your shell. A normal installation copies the package and its Bash/Tern
helpers into uv's tool environment. The source checkout can be moved or removed.

## Development and removal

For development, use an editable installation. Source edits take effect without
reinstalling, and the checkout must stay in place.

```sh
uv tool install --editable /path/to/microvm-helper
```

Refresh a normal installation from an updated local checkout.

```sh
uv tool install --reinstall /path/to/microvm-helper
```

To remove the CLI, run

```sh
uv tool uninstall microvm-helper
```

Uninstalling the command preserves VM state. Stop and collect any running workers
before removing the tool. Deleting workers remains an explicit lifecycle action.
The source launcher (`./microvm`) and optional symlink installer (`./install.sh`)
remain available with Python 3.11+ on PATH. A symlink installation requires keeping
its checkout in place. When switching from `install.sh` to uv, remove the old
`microvm` symlink first if it points at this checkout. uv preserves existing
commands rather than replacing them silently.

## Storage and host state

State defaults to `${XDG_STATE_HOME:-~/.local/state}/microvm`, outside every source
repo. `MICROVM_STATE_DIR` may select another canonical absolute private directory
without symlinks, double quotes or newlines. Use one pool per host because separate pools
do not coordinate network slots. The shared pool keeps downloads, global worker
reservations and shared environment bases. A base's identity comes from its build
fingerprint. Source paths do not distinguish images. Worker lifecycle and collection
remain available without the original source checkout.

The on-disk state separates shared assets, prepared bases and individual workers.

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

Keep this directory private because worker disks and snapshots can contain source code
and credentials. The command uses filesystem locks to serialize each worker's
lifecycle, network reservations and builds of each shared base definition. Different
workers can run at the same time without sharing writable guest filesystems.

## Guest software

Firecracker 1.18.0, Ubuntu 24.04 seed, Linux 6.18.56 and Codex 0.167.0 use
pinned download URLs and SHA-256 checks. Apt packages use current signed
Ubuntu/Docker repositories.

[Back to the README](../README.md)
