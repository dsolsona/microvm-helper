# Verification

Verified 2026-11-14 on Linux x86_64 with Python 3.14.

- `make test`: 20 standard-library tests plus the inherited/adapted Tern checks;
  all passed using reflink-capable storage, 4.34 seconds total. Shell syntax is
  checked for the launcher, installer and both example base hooks.
- On `/tmp`, the same run passed with one explicit skip: the filesystem does not
  support reflinks. Its CoW failure path was checked instead. Setting
  `MICROVM_TEST_STORAGE=/path/on/reflink/filesystem` runs the atomic-base test on
  another filesystem. The successful run used storage on the repos filesystem.
- Independent review found and corrected existing-worker reuse outside a Git
  checkout, first Codex attachment for Tern-enabled prepared workers, and extra-repo
  executable permissions missing from fingerprints. Regression tests pass.
- Snapshot checks execute real Git clone/bundle/worktree/archive operations for
  two dirty repositories, including deleted/new/ignored files, independent Git
  databases and per-repository collection artifacts. SSH/SCP use local boundary
  fixtures; they do not contact running guests or transfer real logins.
- Image checks exercise credential/home/identity removal, dependency preservation,
  refusal of guest directory symlinks into host files, real filesystem reflinks,
  atomic base publication and preservation after a failed sealing operation.
- Tern checks cover dedicated-key creation/reuse/concurrency, preservation of
  personal SSH settings, unsafe-key refusal, address/fingerprint validation,
  session startup/recovery, task preservation and connection/trust failures.
- Installer smoke checks execute the symlinked command from outside a Git checkout
  and verify refusal to overwrite an unrelated command.
- The host prerequisite command, `microvm check`, failed as expected because
  `/dev/kvm` is unavailable in this session. `/dev/net/tun` is also unavailable.

Not verified here: a real Firecracker boot, privileged loop mounts/jailer/firewall
operations, guest apt/download installation, real multi-VM networking, native
laptop Tern attachment, Python 3.11 specifically, or the example hooks against the
actual target repositories. These are live acceptance gaps; passing offline tests
does not establish them. No existing Almanac worker, login or personal SSH config
was used or changed.

Live acceptance on a capable host: install/link the command, run `microvm check`,
initialize a disposable committed repo with a plain profile, build its base, run
two workers, verify separate code/disks and internet isolation, edit/collect both,
then stop/start and explicitly delete them. Repeat with the chosen optional tool
profile and verify Tern reconnect without replaying a prompt. Keep real project
workers and logins separate from that trial.

## uv packaging

Verified 2026-11-14 with uv 0.13.7 and Python 3.14:

- `make test` passes: 22 tests plus Tern checks, 5.27 seconds total using
  reflink-capable test storage. All shell syntax checks pass.
- The new installation regression builds an sdist and a wheel offline with uv's
  bundled backend. The wheel contains the launcher, Python/Tern helpers and
  Apache license/NOTICE files, with no runtime `Requires-Dist` dependencies.
- Wheel installation and normal local-directory installation run after moving the
  source away. Editable installation resolves to its source directory. Commands
  run from outside the checkout with a deliberately broken system `python3` on
  PATH; init/config/list/status, Tern runtime checks and offline image path checks
  still work using the installed interpreter. Guest session inspection retains
  the guest's Python, independently of the host interpreter.
- All uv installations, caches and executables in the regression live in private
  temporary directories and are uninstalled afterward. No personal uv tool
  environment or shell PATH was changed.
- An independent review inspected both distribution formats, including source
  shim permissions, example dot-directories, helper paths, interpreter routing
  and source-import isolation. No remaining actionable finding was reported.
- Focused Python, Markdown link, shell example and TOML syntax checks pass.

GitHub installation and automatic Python downloads were not exercised. There is
no remote project URL yet; the tests use the existing interpreter and disable
network access. Real sudo and live-VM acceptance gaps above remain unchanged.

## Shared bases, prerequisite checklist and 20 GiB default

Verified 2026-11-15 with `make test`: 30 tests and Tern checks pass in 7.60 seconds
using reflink-capable test storage; there are no skips in that run.

- Different repositories with matching declared build inputs reuse a cached base
  without allocating a seed name or network slot. Package order/duplicates,
  CPU/RAM sizing and worker setup hooks do not create unnecessary definitions.
  Package, base-hook, lockfile and disk changes distinguish incompatible bases.
- Cache metadata mismatch is refused. Explicit `base --rebuild` bypasses reuse.
  Real filesystem reflinks clone one shared base for two repositories: worker SSH
  keys differ, and editing one disk leaves the other disk and base unchanged.
- Publication failure preserves the previous immutable generation and seed.
  Ready legacy workers restore their saved profiles, including old 80 GiB disks,
  without accessing a removed source checkout.
- Review identified a partial-setup relabeling defect: retrying a 40 GiB worker
  without its original override could stamp the 20 GiB fingerprint. The failing
  reproduction now passes: an image-definition marker pins resumable setup to its
  original definition, unknown legacy partial disks are preserved and refused,
  and new profiles retain effective disk overrides. A matching interrupted setup
  still resumes successfully. No disk is automatically shrunk.
- Positive and negative prerequisite fixtures verify check marks/crosses, all-error
  reporting, no persistent VM state, no sudo prompt, and a nonzero failure status.
  The real local `microvm check` reports absent KVM/TUN devices rather than claiming
  host readiness; live boot and privileged networking remain unverified.
- The installed uv command, packaged assets, Python interpreter routing, README
  links/examples and Python/TOML/shell syntax continue to pass focused checks.

Existing `disk_gib = 80` configuration entries remain explicit settings. Change
those entries to 20 before building a new 20 GiB definition. Old per-repository
base directories are retained; build a shared generation to adopt the new layout.

## Optional agent-proxy integration

Reviewed the full branch from `4eea017` on 2026-12-16 in the development VM.
With uv 0.13.16 on a temporary PATH, the default `make check` ran 72 tests
in 15.052 seconds, with 66 passing and six skipped. With both opt-in tests
enabled, 68 passed and four skipped in 19.161 seconds. All four remaining
skips require reflinks unavailable on this filesystem. Both runs passed
shell syntax and Tern checks. `git diff --check 4eea017` passed.

To include the opt-in tests, use a disposable Linux guest with OpenSSH
server, noninteractive guest sudo, OpenSSL, uv and independent temporary
binaries. The SSH test starts loopback sshd with generated host and client
keys and a temporary authorized keys file. Do not run this opt-in test on
a production host.

```sh
MICROVM_TEST_SSHD=1 MICROVM_TEST_AP=/absolute/path/to/ap \
  MICROVM_TEST_GH=/absolute/path/to/gh make check
```

The review rebuilt the client from agent-proxy `a7911a6` in a private
temporary directory. The reference checkout stayed clean.

```sh
work=$(mktemp -d)
CGO_ENABLED=0 GOPROXY=off go build -mod=readonly -o "$work/ap" ./cmd/ap
```

Ubuntu gh 2.45.0 was extracted to a temporary directory. Tests used the real managed
HTTP daemon with isolated HOME and XDG paths. They exercised stock Git
through the wrapper for init, commit, status, an alternate index and a
local clone. The real ap client ran Git remote URL resolution without a
network request, gh version and a stand-in gh that calls Git.
A disposable CONNECT/TLS server tested the GitHub probe with process
ownership mocked. A separate listener test verified refusal before
sending a password. Two concurrent SSH masters exercised forwarding, lock
release, conflict handling, interruption, missing and stale sockets, repair
and cleanup. Three additional SSH runs passed without leftover fixture
processes. Invalidating `known_hosts` forced a fresh SSH check.
Removing the control socket prevented a fallback SSH command. Launcher
fixtures covered approval, missing profiles, partial workers, seed selection,
setup failure and the hook environment. Both Codex runner paths executed
a fake Codex command with isolated environment variables and stubbed launchers.

A separate dual-mode loopback smoke test redirected the installer to private
temporary paths with disposable listeners, a test password and an offline
certificate placeholder. Both installation passes succeeded. The second
reused the binary, client files had mode 0600 and Git and gh version checks
ran through the wrappers. A private tmux server ran a shell that sourced
the generated profile script and checked the variables and both clients.
This fixture used temporary tool paths and did not boot the Ubuntu image.

No Firecracker boot, host networking changes, personal logins, keyring,
live GitHub App, provider traffic or real Codex session were used. See the
[host smoke test](agent-proxy.md#host-smoke-test) for the remaining VM check.

Host verification on Python 3.14 initially saw a broken pipe in the
disposable TLS server after the probe closed. Disabling TLS 1.3 session
tickets in that fixture retained the assertion that the client sends no
application data. The focused test then passed 30 consecutive runs.
Host make check passed 70 of 72 tests, including the four reflink checks
skipped in the guest. The two guest-only integration tests were skipped
on the host. Tern checks passed.
