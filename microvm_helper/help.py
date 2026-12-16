"""Shared help for the public command and Bash launcher."""
import sys
from textwrap import dedent


# summary, arguments, details, examples
COMMANDS = {
    'init': (
        'Write a commented repository profile without overwriting an existing file.',
        '[--repo PATH]',
        '''Creates .microvm.d/config.toml in a Git checkout. Edit packages, optional
        tools and hooks there, then run microvm base. No VM is created.''',
        'microvm init\nmicrovm init --repo /path/to/project'),
    'config': (
        'Validate and print the repository configuration as JSON.',
        '[--repo PATH]',
        '''Resolves .microvm.d/config.toml, hooks, repositories and resource settings.
        With no profile, uses a plain SSH guest. No VM is created.''',
        'microvm config\nmicrovm config --repo /path/to/project'),
    'check': (
        'Check host prerequisites without creating state or requesting sudo.',
        '',
        '''Checks Linux/KVM, TUN, cgroup v2, IPv4 forwarding and required tools.
        Reports every failure and exits nonzero if any check fails. No repo needed.
        Reflink support is checked later, when cloning disks.''',
        'microvm check'),
    'base': (
        'Reuse or build the shared dependency base for this repository.',
        '[NAME|info] [--repo PATH] [--rebuild]',
        '''A matching cached base is reused without booting a seed. On a cache miss,
        creates a seed, installs dependencies, runs hooks.base and seals its disk.
        NAME explicitly selects a prepared seed to seal; otherwise generates a name.
        The seed is stopped and preserved. Existing workers keep their own disks.
        Repo edits, lockfiles and hook changes never invalidate a prepared base.
        Use --rebuild when you choose to refresh packages or prepared caches.
        Use base info [--repo PATH] to print the current generation and build
        manifest as JSON without starting a VM. info is reserved for inspection
        and cannot be combined with --rebuild.
        Next: microvm run worker-one''',
        'microvm base\nmicrovm base info\nmicrovm base --rebuild\nmicrovm base prepared-seed'),
    'bases': (
        'List shared base generations across repositories.',
        '',
        '''Shows definition, generation, current/retained/incomplete status, build
        time in UTC, known repositories and readable allocated size. Shared bases
        can list multiple repositories. Seed details remain in base info.
        Definition hashes use
        12-character prefixes; base info shows full hashes and exact bytes.
        No repository, sudo or VM is needed.
        Older bases have unknown build metadata. Allocated bytes include shared
        reflink blocks and do not estimate space reclaimable by deletion.''',
        'microvm bases\nmicrovm base info --repo /path/to/project'),
    'setup': (
        'Prepare a worker without opening an interactive terminal.',
        '[NAME] [--repo PATH]',
        '''Requires a matching base: run microvm base first. Clones its disk, copies
        this checkout (including dirty, non-ignored files), transfers optional
        logins and runs hooks.setup. Generates a worker name if NAME is omitted.
        Agent-proxy requires a name and host approval, for example
        MICROVM_AGENT_PROXY=api:http microvm setup api.
        An existing prepared worker keeps its files and settings.
        Next: microvm ssh NAME, or microvm codex NAME when Codex is enabled.''',
        'microvm setup worker-one\nmicrovm ssh worker-one'),
    'run': (
        'Prepare or reuse a worker and open its shell or Codex.',
        '[NAME] [--repo PATH] [--prompt TEXT|-]',
        '''Run microvm base first to prepare dependencies. If the matching base is
        missing, this command exits without creating or starting a VM and prints
        the base command to run. A new worker gets an
        independent disk and a snapshot of this checkout, including dirty files.
        Generates a worker name if NAME is omitted; prints it for later commands.
        Agent-proxy requires a name and host approval, for example
        MICROVM_AGENT_PROXY=api:http,github microvm run api.
        Prints the name before preparation and the running state before attaching,
        with commands to reconnect and stop the worker.

        By default, opens a guest shell. With codex = true, opens interactive Codex
        in tmux, or native Tern when tern = true. --prompt optionally supplies an
        initial task; it requires Codex. Disconnecting leaves the worker running.
        Existing workers retain their original code, settings and session.
        If Codex has exited, resumes the latest saved conversation for its workspace,
        or starts fresh without history. An explicit --prompt starts fresh.
        Reconnect: microvm ssh NAME or microvm codex NAME.
        Later host edits do not sync automatically.''',
        'microvm run\nmicrovm run worker-one\n'
        "microvm run api --prompt 'Investigate the failing tests'\n"
        'microvm run api --prompt "$(cat task.txt)"\nmicrovm codex api'),
    'list': (
        'List all workers across repositories, including partial setups.',
        '[--long]',
        '''Shows name, running/stopped/partial state, IP, repository, configured
        CPU/RAM and shell/Codex terminal type. Resources come from the worker's
        VM configuration, including creation-time overrides; these are not live usage.
        --long adds full repository paths, allocated disk size, base definition
        prefix, preparation stage and creation/last-start timestamps in UTC.
        Older workers have unknown timestamps. Disk allocation includes shared
        reflink blocks and is not reclaimable space. Missing metadata is unknown.
        No repo is needed and no guest connection is made.
        Use a listed name with status, ssh, codex or stop.''',
        'microvm list\nmicrovm list --long\nmicrovm status worker-one'),
    'status': (
        'Report whether a named worker is running.',
        'NAME',
        '''Does not boot the worker or require its original repository.
        Checks gateway and SSH tunnel health for agent-proxy workers.
        Find worker names with microvm list.''',
        'microvm status worker-one'),
    'start': (
        'Boot an existing worker and wait for SSH without attaching.',
        'NAME',
        '''Reuses the worker disk and saved settings; no source checkout is needed.
        To attach afterward, use microvm ssh NAME or microvm codex NAME.''',
        'microvm start worker-one\nmicrovm ssh worker-one'),
    'ssh': (
        'Open a shell in an existing worker, starting it if necessary.',
        'NAME',
        '''Opens the dev shell in /home/dev/workspace/.worktrees/codex.
        Uses the worker's saved settings; no source checkout is needed.
        Exiting the shell leaves the worker running. Stop it with microvm stop NAME.''',
        'microvm ssh worker-one'),
    'codex': (
        'Open, resume or reconnect to Codex in an existing Codex-enabled worker.',
        'NAME [--prompt TEXT|-]',
        '''Starts the worker if needed and attaches using its saved Tern/tmux settings.
        If no Codex process is running, resumes the latest saved conversation for
        the worker workspace, or starts fresh without history. An explicit --prompt
        starts a fresh conversation. An existing session is preserved and refuses
        a replacement prompt.
        Reconnecting never replays an earlier task. No source checkout is needed.
        Requires codex = true in the saved profile; otherwise use microvm ssh NAME.''',
        'microvm codex api\nmicrovm codex api --prompt "Investigate the failing tests"'),
    'stop': (
        'Shut down a worker cleanly while preserving its disk and credentials.',
        'NAME',
        '''Ends guest processes and removes the worker's active network rules.
        No source checkout is needed. Resume later with microvm start NAME,
        microvm ssh NAME or microvm codex NAME.''',
        'microvm stop worker-one\nmicrovm start worker-one'),
    'collect': (
        'Retrieve worker commits and uncommitted changes for local review.',
        'NAME',
        '''Close guest tmux/Tern tasks first; active or unknown session state is refused.
        Starts the worker if needed and retrieves all its repositories into a private
        results directory, printing the path. Each repo gets repo.bundle,
        changes.patch, untracked.tar.gz, status.txt, head.txt and base.txt.
        Nothing is applied to your host checkout. Review results before applying.
        No source checkout is needed.''',
        'microvm collect worker-one'),
    'delete': (
        'Permanently delete a named worker and its credentials.',
        'NAME',
        '''Stops the worker and removes its disk, snapshots, collected results and
        local Tern registration. This cannot be undone; there is no confirmation.
        Collect and save any results elsewhere before deleting.
        An explicit NAME is required; shared dependency bases are retained.
        No source checkout is needed.''',
        'microvm collect worker-one\n'
        '# Save the printed results directory elsewhere before deleting.\n'
        'microvm delete worker-one'),
    'help': (
        'Show the command list or help for one command.',
        '[COMMAND]',
        '''Help does not read profiles, create state or start VMs.
        microvm COMMAND --help and microvm help COMMAND show the same help.''',
        'microvm help\nmicrovm help run\nmicrovm run --help'),
}

OPTIONS = {
    '--long': '--long         Show full worker paths, disk, base, stage and timestamps.',
    '--repo': '--repo PATH     Use this Git checkout instead of the current directory.',
    '--prompt': '--prompt TEXT|- Supply an initial Codex task; - reads stdin (Ctrl-D to finish).',
    '--rebuild': '--rebuild       Build a fresh base even when a matching cached base exists.',
}

ENVIRONMENT = '''\
Environment:
  VM_CPUS, VM_MEMORY_MIB, VM_DISK_GIB override new-worker resource settings.
  Defaults: 2 CPUs, 4096 MiB RAM, 20 GiB sparse disk; clones inherit base disk size.
  MICROVM_STATE_DIR selects a private, canonical absolute shared state directory.
  Default: $XDG_STATE_HOME/microvm, or ~/.local/state/microvm.
  Use one state pool per host so workers coordinate network allocations.
'''


def show_help(command=None):
    if command is None:
        print('Usage: microvm COMMAND [NAME] [OPTIONS]\n')
        print('Persistent Firecracker development workers with reusable dependency bases.\n')
        print('Commands:')
        for name, (summary, *_rest) in COMMANDS.items():
            print(f'  {name:<8} {summary}')
        print(dedent('''
            First use (in your Git repository):
              microvm check
              microvm init                 # edit .microvm.d/config.toml
              microvm base                 # prepare reusable dependencies
              microvm run worker-one       # open a shell or interactive Codex

            Use microvm COMMAND --help or microvm help COMMAND for options and examples.
            -h, --help shows help without reading profiles or starting a VM.
            '''))
        print(ENVIRONMENT)
        print('Host: x86_64 Linux, KVM, sudo and reflink-capable storage; run as your normal user.')
        return
    if command not in COMMANDS:
        raise ValueError(f"unknown command: {command}; see microvm --help")
    summary, arguments, details, examples = COMMANDS[command]
    print(f'Usage: microvm {command} {arguments}'.rstrip() + '\n')
    print(summary + '\n')
    print('\n'.join(line.strip() for line in details.splitlines()) + '\n')
    if 'NAME' in arguments:
        print('NAME: 1..32 lowercase letters, digits or hyphens, starting with a letter.\n')
    print('Options:\n  -h, --help      Show this help and exit.')
    for option, description in OPTIONS.items():
        if option in arguments:
            print(f'  {description}')
    print('\nExamples:')
    for line in examples.splitlines():
        print(f'  {line}')
    if command in ('base', 'setup', 'run'):
        print('\n' + ENVIRONMENT.rstrip())
    print('\nSee microvm --help for all commands.')


if __name__ == '__main__':
    show_help(sys.argv[1] if len(sys.argv) > 1 else None)
