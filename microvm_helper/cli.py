#!/usr/bin/env python3
"""Portable Firecracker development workers; see README.md."""
import json
import os
from pathlib import Path
import re
import subprocess
import sys

ROOT = Path(__file__).resolve().parent
from . import bases, config
from .help import COMMANDS, show_help


def _main():
    args = sys.argv[1:] or ['--help']
    if args[0] in ('--help', '-h', 'help'):
        if len(args) > 2 or (args[0] != 'help' and len(args) > 1):
            raise ValueError('use microvm --help or microvm help COMMAND')
        command = args[1] if len(args) == 2 else None
        show_help('help' if command in ('--help', '-h') else command)
        return
    if args[0] not in COMMANDS:
        raise ValueError(f'unknown command: {args[0]}; see microvm --help')
    source = Path.cwd()
    index = 1
    name = None
    if index < len(args) and not args[index].startswith('-'):
        name = args[index]
        index += 1
    seen = set()
    while index < len(args):
        option = args[index]
        if option in ('--help', '-h'):
            show_help(args[0])
            return
        if option == '--rebuild' and args[0] == 'base' and option not in seen:
            seen.add(option)
            index += 1
            continue
        if option == '--long' and args[0] == 'list' and option not in seen:
            seen.add(option)
            index += 1
            continue
        if option not in ('--repo', '--prompt') or option in seen or index + 1 >= len(args):
            raise ValueError(f'unknown, duplicate or incomplete option: {option}; '
                             f'see microvm {args[0]} --help')
        seen.add(option)
        if option == '--repo':
            source = Path(args[index + 1])
        index += 2
    if name is not None and not re.fullmatch(r'[a-z][a-z0-9-]{0,31}', name):
        raise ValueError('NAME must be 1..32 lowercase letters, digits or hyphens')
    if args[0] == 'list' and (name or seen - {'--long'}):
        raise ValueError('use microvm list [--long]')
    if args[0] == 'bases':
        if name or seen:
            raise ValueError('use microvm bases without names or options')
        bases.list_bases(config.state_directory())
        return
    if args[0] == 'base' and name == 'info':
        if seen - {'--repo'}:
            raise ValueError('use microvm base info [--repo PATH]')
        bases.info(config.state_directory(), config.fingerprint(config.load(source)))
        return
    if args[0] == 'init':
        repo = config.checkout(source)
        directory = repo / '.microvm.d'
        directory.mkdir(exist_ok=True)
        with (directory / 'config.toml').open('x') as file:
            file.write(config.DEFAULT)
        print(f'Created {directory / "config.toml"}')
        return
    saved = config.state_directory() / 'instances' / (name or '') / 'profile.json'
    if args[0] in ('list', 'status', 'stop', 'delete', 'start', 'ssh', 'codex', 'collect', 'check'):
        # Global worker lifecycle still works when its source checkout has moved.
        profile = dict.fromkeys(config.FLAGS, False)
        profile.update(repo=str(source.resolve()), packages=[],
                       dependencies=[], repositories={}, hooks={},
                       vm=dict(cpus=2, memory_mib=4096, disk_gib=20))
    elif args[0] in ('run', 'setup') and name and saved.is_file():
        profile = json.loads(saved.read_text())
    else:
        profile = config.load(source)
    if args[0] == 'config':
        print(json.dumps(profile, indent=2))
        return
    env = dict(os.environ, MICROVM_PROFILE=json.dumps(profile), MICROVM_PYTHON=sys.executable)
    os.execvpe('bash', ['bash', str(ROOT / 'launcher.sh'), *args], env)


def main():
    try:
        _main()
    except (ValueError, OSError, subprocess.SubprocessError) as error:
        sys.exit(f'microvm: {error}')
