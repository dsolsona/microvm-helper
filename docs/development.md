# Contributing

From a checkout of microvm-helper, use `./microvm --help` or an
[editable installation](installation.md#development-and-removal). Run
the shell syntax checks, unit tests and Tern checks before submitting changes.

```sh
make check
```

Tests require uv, Python 3.11+ and the local shell/Git tools. They use standard
Python libraries and cover configuration, hooks/fingerprints, shared allocation,
saved profiles, dirty multi-repo snapshots/results, and Tern keys, trust, session
recovery and failures. The installation test builds a source distribution and
wheel, checks packaged helpers and license notices, then uses private uv tool
and cache directories to install from the wheel, a local checkout and an editable
checkout. It exercises the installed command outside the source tree with a broken
system `python3` on PATH. Host helpers use the installed command's Python.
Guest provisioning uses the guest's own Python.
No tests create real VMs, modify your personal SSH configuration or use your logins.
See [verification.md](verification.md) for actual verification and gaps.

[Back to the README](../README.md)
