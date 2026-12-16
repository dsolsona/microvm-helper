# Sharing and refreshing bases

Run `microvm base` after changing packages, tools or disk capacity. Run
`microvm base --rebuild` when the environment settings stay the same but
you want to refresh a base hook, cached dependencies or system packages.
Use a new worker to pick up the result.

Bases are cached by environment settings, independently of repository path or
Git identity. Ten repos with matching packages, tools and disk capacity can reuse
one prepared image. A repo may also reuse that image
after being moved to another directory.

Only these settings select the base.

- Apt package names, normalized as a set, and optional Docker/Codex/Tern runtimes.
- Optional GitHub CLI installation (either `github_auth` or `agent_proxy.github`).
- Effective disk capacity, including a `VM_DISK_GIB` override.

Repository files, lockfiles, Git history, hook contents and helper recipe updates
never invalidate a prepared base. Legacy
`dependencies` lists are accepted but no longer used for base selection.
Every new worker receives the invoking checkout's current files after cloning
the base. Changing host files later does not synchronize an existing worker.
Use `hooks.setup` for repository-specific preparation that must run on each new
worker, including installing dependencies from its current lockfiles. A base
hook only runs when you explicitly build or rebuild a base.

Keep secrets and project-specific files out of shared caches. A different
repository can inherit them. See [guest hooks](configuration.md#guest-hooks-and-code-layout).

## Inspect the cache

`microvm base` reports and reuses an existing complete match without starting a
seed. A miss builds a new definition. Each worker still gets its own writable
disk, machine identity, source snapshot and optional credentials.

Inspect cached bases without starting a VM.

```sh
microvm bases                         # all shared generations. No repo needed
microvm base info                     # current generation for this checkout, as JSON
microvm base info --repo /path/to/repo
```

New generations include a `manifest.json` recording their definition, UTC build
time, originating seed, requested packages, enabled tools and disk capacity.
Inspection also reports the generation path and allocated bytes. The list shows
known repository names in `REPOS` (multiple repos may share a base). Seed names
are build details available in `base info`. The list marks
generations as current, retained or incomplete. Older bases remain usable and
show unknown build metadata. The list uses 12-character definition prefixes,
UTC timestamps and readable disk sizes. `base info` retains the full definition
and exact byte counts. Allocated bytes include shared reflink blocks, so
they are not a measure of reclaimable space. These commands do not delete images.
`info` is reserved by `microvm base` for inspection rather than seed selection.

## Rebuilds and older installations

Use `microvm base --rebuild` to refresh a matching environment from a fresh seed,
for example to update apt packages without changing the package list. It atomically
replaces that definition's current generation. Existing workers and previous
generations stay unchanged. A failed rebuild leaves the previous base selected.
`microvm base NAME` explicitly adopts and seals a matching prepared seed, refusing
active tasks or mismatched definitions. Retained generations, stopped seeds and
collected results need explicit manual cleanup when no longer needed. Interrupted
preparation is preserved for diagnosis rather than overwritten. A partial worker
can resume only with the image definition recorded at creation. A mismatch is
refused. Legacy partial workers without that record require a new worker name.
Already-ready legacy workers continue to start and reconnect normally.

Older versions kept bases under `projects/<repo-id>/`. Those bases and existing
worker disks remain on disk. Run `microvm base` once to build a shared generation
using the new fingerprint. Old images are not automatically relabeled or shrunk.

Existing shared bases with the older source-dependent identity are reused using
their saved worker profiles to verify packages, tools and actual disk capacity.
The launcher creates a reflinked generation under the stable environment key.
It does not boot a seed, reinstall packages or change the original base disk.

[Back to the README](../README.md)
