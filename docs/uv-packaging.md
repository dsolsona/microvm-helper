# uv packaging

> Historical design notes. See the [README](../README.md) and [current base selection rules](shared-bases.md) for current behavior.

Package the existing Python/Bash tool as an installable CLI. Keep the current
source-checkout command and installer working. No runtime Python dependencies;
uv_build is used only during builds. No publication or global installation.

- [x] Add a failing installation regression: build wheel/sdist, install into private
  uv directories, hide the source checkout, run init/config/list/status and Tern
  validation outside it, with a broken system python3 on PATH.
- [x] Move reusable files into microvm_helper, add pyproject metadata and console
  entry point, keep a source shim, pass sys.executable through every host-side
  Python invocation including privileged offline image edits. Guest commands
  continue using the guest's Python.
- [x] Adapt existing tests and developer commands; update README with uv local,
  Git and editable installs, upgrades/uninstall, and clarify system prerequisites.
- [x] Run the focused suite and real uv installation checks. Record actual results
  and remaining live-VM gaps. Review the diff, then copy only this change back to
  the independent project, preserving any concurrent edits and Git-free state.
