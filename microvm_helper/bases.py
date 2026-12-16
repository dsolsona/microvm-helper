"""Read-only base inspection and publication metadata."""
from datetime import datetime, timezone
import fcntl
import json
import os
from pathlib import Path
import sys
import subprocess
import tempfile


ARTIFACTS = ('rootfs.ext4', 'vmlinux', 'firecracker', 'jailer', 'dependencies.sha256')


def migrate(pool, source, definition):
    """Reindex a compatible sealed disk with reflinks, preserving the original."""
    pool.mkdir(parents=True, mode=0o700, exist_ok=True)
    with (pool / 'base-image.lock').open('w') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if (pool / 'base-image').exists():
            return
        (pool / 'base-images').mkdir(exist_ok=True)
        image = Path(tempfile.mkdtemp(prefix='image.', dir=pool / 'base-images'))
        subprocess.run(['cp', '--reflink=always', '--preserve=mode', '--',
                        *(str(source / name) for name in ARTIFACTS[:-1]), str(image)], check=True)
        (image / 'dependencies.sha256').write_text(definition + '\n')
        metadata = dict(definition=definition, created_at=None, seed=None, imported_from=str(source))
        (image / 'manifest.json').write_text(json.dumps(metadata, indent=2) + '\n')
        for name in ('rootfs.ext4', 'vmlinux', 'dependencies.sha256', 'manifest.json'):
            (image / name).chmod(0o400)
        for name in ('firecracker', 'jailer'):
            (image / name).chmod(0o500)
        (image / 'current').symlink_to(image)
        (image / 'current').replace(pool / 'base-image')
    print('Reused existing base under its stable environment identity (no rebuild).')


def record(image, definition, seed, profile):
    tools = {key: profile[key] for key in ('docker', 'codex', 'tern')}
    tools['github_cli'] = profile['github_auth'] or profile.get('agent_proxy', {}).get('github', False)
    manifest = dict(definition=definition, seed=seed, repo=Path(profile['repo']).name,
                    created_at=datetime.now(timezone.utc).isoformat(),
                    packages=sorted(set(profile['packages'])),
                    tools=[key for key, enabled in tools.items() if enabled],
                    disk_bytes=(image / 'rootfs.ext4').stat().st_size)
    temporary = image / 'manifest.json.part'
    temporary.write_text(json.dumps(manifest, indent=2) + '\n')
    temporary.replace(image / 'manifest.json')


def describe(image, definition, current):
    manifest = image / 'manifest.json'
    try:
        data = json.loads(manifest.read_text()) if manifest.exists() else {}
        if not isinstance(data, dict):
            raise ValueError('expected a JSON object')
    except (ValueError, UnicodeError) as error:
        data = {'manifest_error': str(error)}
    complete = 'manifest_error' not in data and all((image / name).is_file() for name in ARTIFACTS)
    data.update(definition=definition, generation=image.name, path=str(image),
                status=('current' if current else 'retained') if complete else 'incomplete',
                allocated_bytes=sum(path.stat().st_blocks * 512 for path in image.iterdir()
                                    if path.is_file()))
    data.setdefault('created_at', None)
    data.setdefault('seed', None)
    return data


def list_bases(state):
    images = sorted((state / 'bases').glob('*/base-images/*'))
    if not images:
        print('No bases found.')
        return
    repositories = {}
    for path in (state / 'instances').glob('*/profile.json'):
        try:
            profile = json.loads(path.read_text())
            repo = profile['repo']
            if not isinstance(repo, str) or not repo:
                continue
            key = (path.parent / 'image-definition.sha256').read_text().strip()
            repositories.setdefault(key, set()).add(Path(repo).name)
        except (OSError, ValueError, KeyError, TypeError):
            continue
    rows = [('DEFINITION', 'GENERATION', 'STATUS', 'CREATED (UTC)', 'REPOS', 'ALLOCATED')]
    for image in images:
        if not image.is_dir():
            continue
        pool = image.parent.parent
        data = describe(image, pool.name, (pool / 'base-image').resolve() == image.resolve())
        repos = set(repositories.get(pool.name, ()))
        if isinstance(data.get('repo'), str) and data['repo']:
            repos.add(data['repo'])
        if isinstance(data.get('imported_from'), str):
            origin = Path(data['imported_from']).parent.parent.name
            repos.update(repositories.get(origin, ()))
        size = data['allocated_bytes']
        for unit in ('B', 'KiB', 'MiB', 'GiB', 'TiB'):
            if size < 1024 or unit == 'TiB':
                break
            size /= 1024
        rows.append((data['definition'][:12], data['generation'], data['status'],
                     data['created_at'][:19].replace('T', ' ') if data['created_at'] else 'unknown',
                     ','.join(sorted(repos)) or 'unknown', f'{size:.1f} {unit}'))
    widths = [max(len(value) for value in column) for column in zip(*rows)]
    for row in rows:
        print('  '.join(value.ljust(width) for value, width in zip(row, widths)).rstrip())


def info(state, definition):
    pointer = state / 'bases' / definition / 'base-image'
    if not pointer.is_dir():
        raise ValueError('No prepared base for this definition; run microvm base first')
    data = describe(pointer.resolve(), definition, True)
    print(json.dumps(data, indent=2))


if __name__ == '__main__':
    try:
        if sys.argv[1] == 'migrate':
            migrate(Path(sys.argv[2]), Path(sys.argv[3]), sys.argv[4])
        else:
            record(Path(sys.argv[2]), sys.argv[3], sys.argv[4], json.loads(os.environ['MICROVM_PROFILE']))
    except (ValueError, OSError, KeyError, subprocess.CalledProcessError) as error:
        sys.exit(f'microvm: {error}')
