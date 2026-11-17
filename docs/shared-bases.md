# Shared environment bases

Base definitions are shared by their effective build inputs, independent of repo
path or Git identity. Packages are normalized as a set. The key covers Docker,
Codex, Tern, optional GitHub CLI installation, disk capacity, base-hook bytes,
declared dependency files, extra checkout snapshots used by a base hook, and the
guest image recipe version. CLI help, output and lifecycle edits do not change
the key. Bump `BASE_IMAGE_VERSION` only for OS/kernel/runtime, provisioning or
sealing changes. Worker setup hooks, login transfer, CPU and RAM sizing
do not distinguish reusable dependency disks.

Store definitions under `bases/<fingerprint>/` in the private shared state pool.
Keep immutable generations and an atomic `base-image` pointer per definition.
Unnamed `base` reuses a complete matching image before reserving a seed name or
network slot. `base --rebuild` builds a fresh generation; `base NAME` explicitly
adopts/seals a compatible seed. Failed rebuilds preserve the previous pointer.
Workers always retain separate disks, source snapshots, identities and logins.

New base disks default to 20 GiB. Existing disks are not resized. Existing explicit
80 GiB settings remain valid. Old per-project bases remain available on disk but
are not relabeled into the new cache: the old fingerprint included different
inputs. Build one shared generation to adopt the new layout.

Prerequisite reporting shows each checked host capability and required command,
with a check mark or cross. Failures are collected before returning nonzero;
checks never create persistent VM state or prompt for sudo. Reflink capability
is still verified by actual cloning rather than inferred from filesystem names.

Acceptance:

- [x] Equivalent definitions in distinct repos use one base; packages, hook,
      lockfile or disk changes select another definition.
- [x] Cache hits allocate no seed or networking; explicit rebuild bypasses reuse.
- [x] Fresh workers select the shared base; old worker lifecycle needs no source
      checkout and preserves old disks/profiles.
- [x] Checklists report both successes and failures; default/template/help use 20.
- [x] Offline suite, uv installation, docs/syntax checks and focused reflink
      publication pass; live-VM gaps remain explicit.

Interrupted workers record their image definition before later setup steps. A
retry must match it; otherwise the disk is preserved and setup refuses to mark
it ready. Legacy partial images without this marker require inspection and a new
worker name. Already-ready legacy workers keep their lifecycle behavior. Effective
disk overrides are stored in new profiles, so an ordinary retry retains capacity.
