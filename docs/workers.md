# Running and reconnecting to workers

[Proxy workers](agent-proxy.md) require an explicit name and host approval
for setup, starting and reconnecting. For ordinary profiles,
`base`, `setup` and `run` print a random name when omitted, such as `fuzzy-tiger`.
For a predictable name, run `microvm run worker-one`. Other worker actions
require a name. `microvm setup NAME` prepares without opening a terminal.
`run` prints the worker name before preparation, confirms when it is running and
shows shell/Codex reconnection and stop commands before attaching. If its matching
base is missing, it exits before creating or starting a VM and prints the exact
base command to run. A later preparation failure preserves the worker and shows
how to inspect its status.

Worker names are global across repos. Existing worker actions use the profile
stored at creation, so edits to another repo's configuration cannot change their
terminal backend or collection layout. Use a new worker to adopt changed settings.
Linked worktrees also share matching bases and copy the invoking checkout's actual files.
`--repo /path/to/checkout` selects the source explicitly for `base`, `setup` or `run`.

## Inspect and manage workers

```sh
microvm list
microvm list --long          # full paths, disk, base, stage and UTC timestamps
microvm status worker-one
microvm ssh worker-one
microvm stop worker-one      # preserve disk and credentials
microvm start worker-one
```

`list` reads saved host state and shows the repository, configured CPU/RAM and
terminal type without contacting guests. `--long` adds the full repository path,
allocated root disk size, base definition prefix, preparation stage and UTC
creation/last-start timestamps. Existing workers have unknown timestamps until
new starts are recorded. Creation times are recorded only for new workers.
Allocated disk size includes shared reflink blocks and is not reclaimable space.
Missing or invalid profile/VM metadata appears as unknown.

## Codex sessions

```sh
microvm run api --prompt "$(cat task.txt)"
microvm codex api            # reconnect later
```

With Codex enabled, `run` opens interactive Codex. An optional `--prompt` supplies
an initial task and must be nonempty. `--prompt -` reads stdin and supports
terminal editing. Codex runs with full guest access and no approval
prompts. With Tern disabled it runs in guest tmux.
Closing the terminal preserves its process. Stopping the VM ends guest processes.
After stopping the VM or rebooting the laptop, `microvm codex NAME` boots the
worker and resumes its latest saved Codex conversation for the task workspace.
It starts fresh when there is no saved conversation. This also applies to
`microvm run NAME` and restored Tern panes. An explicit `--prompt` starts a fresh
conversation when no session is running. It is never replayed on reconnection.
Conversation recovery preserves saved history. Interrupted commands and tasks
do not automatically continue running.
With Tern enabled, a failed laptop connection leaves the worker and task intact.
Retry using `microvm codex NAME`.
The Tern session uses the worker's name. Reconnecting also renames an older
`codex` session in place, preserving its running task.

## Troubleshooting

- **SSH reports no terminal.** Run from an interactive terminal. Pass a
  short task file as shown above so SSH keeps terminal input. If the worker
  already started, reconnect with `microvm codex api`.
- **Missing or unsuitable terminal, such as xterm-kitty.** Try
  `TERM=xterm-256color microvm codex api` from a compatible terminal.
- **Fingerprint authentication failed.** If this happens during host sudo,
  retry the host authentication prompt. Check `microvm status api` before
  creating another worker.
- **Clone failed with a reflink error.** Check the filesystem backing the
  [state directory](installation.md#storage-and-host-state). A passing
  `microvm check` alone does not confirm reflink support.

## Collect and retire a worker

Collect only after closing guest tasks. Collection refuses active tmux/Tern or
unknown session state. It writes a private results directory in the worker's
state, containing one subdirectory per repo (`workspace` and each extra repo).
Each contains `repo.bundle`, `changes.patch`, `untracked.tar.gz`, `status.txt`,
`head.txt` and the original `base.txt`. Review before applying or extracting results.

See [reviewing results](results.md) for Git commands. Stop with `microvm stop api`.
Only run `microvm delete api` once you have saved everything you need outside
the worker directory. Deletion removes the disk and collected results.

[Back to the README](../README.md)
