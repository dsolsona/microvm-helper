"""Format worker listings from saved host state; never contact guests."""
import json
from pathlib import Path
import sys


def read_json(path):
    try:
        data = json.loads(path.read_text())
        return data if isinstance(data, dict) else {}
    except (FileNotFoundError, ValueError):
        return {}


def read_text(path):
    return path.read_text().strip() if path.is_file() else 'unknown'


def size(value):
    for unit in ('B', 'KiB', 'MiB', 'GiB', 'TiB'):
        if value < 1024 or unit == 'TiB':
            return f'{value:.1f} {unit}'
        value /= 1024


def list_workers(base, records, detailed=False):
    headings = ['NAME', 'STATE', 'IP', 'REPO', 'CPU', 'RAM', 'TERMINAL']
    if detailed:
        headings += ['ALLOCATED', 'BASE', 'STAGE', 'CREATED (UTC)', 'LAST STARTED (UTC)']
    rows = [headings]
    for name, status, address in records:
        state = base / 'instances' / name
        jail = state / 'jailer/firecracker' / name / 'root'
        profile = read_json(state / 'profile.json')
        machine = read_json(jail / 'vm.json').get('machine-config', {})
        if not isinstance(machine, dict):
            machine = {}
        repo = profile.get('repo')
        repo = repo if isinstance(repo, str) and repo else 'unknown'
        memory = machine.get('mem_size_mib')
        cpus = machine.get('vcpu_count')
        codex, tern = profile.get('codex', False), profile.get('tern', False)
        terminal = ('codex/tern' if tern else 'codex/tmux') if codex else 'shell'
        if not profile or type(codex) is not bool or type(tern) is not bool or (tern and not codex):
            terminal = 'unknown'
        row = [name, status, address, repo if detailed else Path(repo).name,
               str(cpus) if type(cpus) is int and 1 <= cpus <= 32 else 'unknown',
               size(memory * 1024**2) if type(memory) is int and 2048 <= memory <= 65536 else 'unknown',
               terminal]
        if detailed:
            disk = jail / 'rootfs.ext4'
            stage = 'image'
            for marker, following in (('image-prepared', 'provisioning'),
                                      ('provisioned', 'checkout'), ('checkout-copied', 'setup'),
                                      ('ready', 'ready')):
                if (state / marker).is_file():
                    stage = following
            row += [size(disk.stat().st_blocks * 512) if disk.is_file() else 'unknown',
                    read_text(state / 'image-definition.sha256')[:12], stage,
                    read_text(state / 'created-at').replace('T', ' ').removesuffix('Z'),
                    read_text(state / 'last-started-at').replace('T', ' ').removesuffix('Z')]
        rows.append([''.join(char if char.isprintable() else '?' for char in value) for value in row])
    widths = [max(map(len, column)) for column in zip(*rows)]
    for row in rows:
        print('  '.join(value.ljust(width) for value, width in zip(row, widths)).rstrip())


if __name__ == '__main__':
    try:
        list_workers(Path(sys.argv[1]), (line.rstrip('\n').split('\t') for line in sys.stdin),
                     detailed=sys.argv[2] == '1')
    except (OSError, ValueError) as error:
        sys.exit(f'microvm: {error}')
