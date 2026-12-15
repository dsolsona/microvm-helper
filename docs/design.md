# Portable development microVMs

> Historical design notes. See the [README](../README.md) and [current base selection rules](shared-bases.md) for current behavior.

An independent Python 3.11+/Bash command, using only standard libraries, extracts
Almanac's Firecracker lifecycle. No Almanac checkout, Makefile or Docker stack is
required. Linux x86_64, KVM, sudo and reflink storage remain host requirements.

`microvm` discovers the current Git checkout and reads `.microvm.d/config.toml`.
Configuration selects guest apt packages, Docker, Codex, Tern, credential transfer,
additional local Git checkouts and dependency inputs. Optional base/setup shell
hooks run **inside the guest**, as dev, with sudo available. Config is data and is
never sourced by the host. The primary checkout is `/home/dev/workspace`, with
an independent `.worktrees/codex`; additional checkouts live in `/home/dev/repos`.

All repositories share one private host state pool and network allocator under
the user's XDG state directory. Equivalent environment definitions share a base
pointer keyed by their normalized build inputs, including hook/dependency contents
and effective disk capacity. Worktrees and different repos can share that base.
Workers have globally unique names; operations on an existing worker use its saved
profile, so changing repository settings cannot change a running task's backend.
Bases include tooling, normalized packages, base-hook bytes and explicitly listed
dependency files in their fingerprint. Worker hooks, CPU/RAM sizing and Codex login
transfer do not affect it; optional GitHub CLI installation does. New disks default
to 20 GiB. See [shared bases](shared-bases.md) for cache and migration semantics.
Worker setup never silently rebuilds or overwrites a disk.

The existing jailer, firewall restrictions, authenticated SSH, offline path checks,
clean shutdown, atomic publication, dirty snapshots, credential stripping and
Tern trust checks are retained. No credentials enter a new seed before sealing.
Hooks are trusted project code and must leave reusable data outside home/tmp;
the base wipes homes, temporary files, logs and machine identity. It refuses
remaining containers before publication. A hook must clean application volumes;
all remaining volumes are listed for inspection before sealing.

Alternatives: repo-specific forks duplicate lifecycle fixes; a host-executed shell
configuration adds unnecessary host execution; a plugin framework adds machinery
without another consumer. A validated TOML profile and two guest hooks suffice.

Implementation and acceptance:

- [x] Config parser and init: reject unknown/unsafe values, keep secrets opt-in,
      discover linked worktrees and sibling checkouts, never execute host hooks.
- [x] Adapt lifecycle: plain SSH without optional runtimes; shared environment bases
      and shared networking; restore saved worker profiles; fingerprint hooks and
      dependencies; copy multiple dirty checkouts; preserve failure evidence.
- [x] Standalone distribution: relocatable launcher, install script, license and
      source attribution, Almanac and minimal job-hunter examples.
- [x] Offline configuration, snapshot, lifecycle and Tern checks; shell/Python
      syntax; document any privileged live boot that could not be exercised.

Distribution uses a Python package with a `microvm` console entry point and
`uv tool install`. The launcher and Tern helpers ship as package assets; host-side
Python subprocesses inherit the installed interpreter explicitly, including offline
image edits through sudo. Guest commands keep using the guest's Python. Runtime
Python dependencies remain empty; `uv_build` is the build-only backend. The source
launcher and symlink installer remain usable for checkout-based development.
