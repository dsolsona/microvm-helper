"""Read-only base inspection and publication metadata."""
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import sys


ARTIFACTS = ('rootfs.ext4', 'vmlinux', 'firecracker', 'jailer', 'dependencies.sha256')


def record(image, definition, seed, profile):
    tools = {key: profile[key] for key in ('docker', 'codex', 'tern')}
    tools['github_cli'] = profile['github_auth']
    manifest = dict(definition=definition, seed=seed,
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
    print('DEFINITION\tGENERATION\tSTATUS\tCREATED\tSEED\tALLOCATED_BYTES')
    for image in images:
        if not image.is_dir():
            continue
        pool = image.parent.parent
        data = describe(image, pool.name, (pool / 'base-image').resolve() == image.resolve())
        print('\t'.join(str(data[key] if data[key] is not None else 'unknown') for key in
                        ('definition', 'generation', 'status', 'created_at', 'seed', 'allocated_bytes')))


def info(state, definition):
    pointer = state / 'bases' / definition / 'base-image'
    if not pointer.is_dir():
        raise ValueError('No prepared base for this definition; run microvm base first')
    data = describe(pointer.resolve(), definition, True)
    print(json.dumps(data, indent=2))


if __name__ == '__main__':
    try:
        record(Path(sys.argv[2]), sys.argv[3], sys.argv[4], json.loads(os.environ['MICROVM_PROFILE']))
    except (ValueError, OSError, KeyError) as error:
        sys.exit(f'microvm: {error}')
