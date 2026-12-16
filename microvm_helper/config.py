"""Validated repository profiles. Configuration never executes on the host."""
import hashlib
import json
import os
from pathlib import Path
import re
import shlex
import subprocess
import sys
import tomllib

FLAGS = ('docker', 'codex', 'tern', 'github_auth', 'codex_auth')
DEFAULT = '''# Optional guest tools and host login transfer (all default to false).
packages = []
docker = false
codex = false
tern = false
github_auth = false
codex_auth = false

# Additional local Git checkouts, copied independently to /home/dev/repos/NAME.
[repositories]
# shared = "../shared"

# Scripts relative to .microvm.d/, run as dev inside the guest (sudo available).
[hooks]
# base = "base.sh"    # prepare reusable dependencies; no host logins available
# setup = "setup.sh"  # once per worker, after copying code and optional logins

[vm]
cpus = 2
memory_mib = 4096
disk_gib = 20
'''


def state_directory():
    default = Path(os.environ.get('XDG_STATE_HOME', str(Path.home() / '.local/state'))) / 'microvm'
    return Path(os.environ.get('MICROVM_STATE_DIR', str(default)))


def git(repo, *args):
    return subprocess.check_output(['git', '-C', str(repo), *args], text=True,
                                   stderr=subprocess.PIPE).strip()


def checkout(path):
    return Path(git(Path(path).expanduser().resolve(), 'rev-parse', '--show-toplevel')).resolve()


def relative_file(root, value):
    if not isinstance(value, str) or not value or Path(value).is_absolute():
        raise ValueError('expected a nonempty relative file path')
    path = (root / value).resolve()
    if not path.is_relative_to(root.resolve()) or not path.is_file():
        raise ValueError(f'file is missing or escapes its directory: {value}')
    return path


def disk_capacity(profile):
    value = os.environ.get('VM_DISK_GIB')
    if value is None:
        return profile['vm']['disk_gib']
    if not re.fullmatch(r'[1-9][0-9]{0,5}', value) or not 16 <= int(value) <= 1024:
        raise ValueError('VM_DISK_GIB must be a decimal integer from 16 to 1024')
    return int(value)


def load(repo):
    repo = checkout(repo)
    directory = repo / '.microvm.d'
    path = directory / 'config.toml'
    data = tomllib.loads(path.read_text()) if path.exists() else {}
    known = set(FLAGS) | {'agent_proxy', 'packages', 'dependencies', 'repositories', 'hooks', 'vm'}
    if unknown := data.keys() - known:
        raise ValueError('unknown configuration: ' + ', '.join(sorted(unknown)))
    for flag in FLAGS:
        value = data.setdefault(flag, False)
        if type(value) is not bool:
            raise ValueError(f'{flag} must be true or false')
    proxy = data.setdefault('agent_proxy', {})
    if not isinstance(proxy, dict) or proxy.keys() - {'http', 'github'}:
        raise ValueError('agent_proxy supports only http and github')
    for mode in ('http', 'github'):
        if type(proxy.setdefault(mode, False)) is not bool:
            raise ValueError(f'agent_proxy.{mode} must be true or false')
    if proxy['github'] and data['github_auth']:
        raise ValueError('agent_proxy.github conflicts with github_auth')
    if data['tern'] and not data['codex']:
        raise ValueError('tern requires codex; disable both for a plain SSH guest')
    if data['codex_auth'] and not data['codex']:
        raise ValueError('codex_auth requires codex')
    packages = data.setdefault('packages', [])
    if not isinstance(packages, list) or any(not isinstance(p, str) or not
            re.fullmatch(r'[a-z0-9][a-z0-9+.-]*(?::[a-z0-9]+)?', p) for p in packages):
        raise ValueError('packages must be apt package names, without options or versions')
    dependencies = data.setdefault('dependencies', [])
    if not isinstance(dependencies, list):
        raise ValueError('dependencies must be a list of relative files')
    # Older profiles may still declare dependencies; source files no longer select bases.
    for value in dependencies:
        if not isinstance(value, str) or not value or Path(value).is_absolute() or '..' in Path(value).parts:
            raise ValueError('dependencies must be relative file paths without ..')
    repositories = data.setdefault('repositories', {})
    if not isinstance(repositories, dict):
        raise ValueError('repositories must be a table of name = local Git checkout')
    for name, source in list(repositories.items()):
        if name == 'workspace' or not re.fullmatch(r'[a-z][a-z0-9-]{0,31}', name) or not isinstance(source, str):
            raise ValueError('repository names must be lowercase letters, digits or hyphens')
        repositories[name] = str(checkout(repo / Path(source).expanduser()))
    hooks = data.setdefault('hooks', {})
    if not isinstance(hooks, dict) or hooks.keys() - {'base', 'setup'}:
        raise ValueError('hooks supports only base and setup')
    for value in hooks.values():
        relative_file(directory, value)
        # Hooks must survive the same snapshot rules as the source checkout.
        result = subprocess.run(['git', '-C', str(repo), 'check-ignore', '-q',
                                 str(Path('.microvm.d') / value)])
        if result.returncode != 1:
            raise ValueError(f'hook must be included in the checkout snapshot: {value}')
    vm = data.setdefault('vm', {})
    limits = {'cpus': (2, 1, 32), 'memory_mib': (4096, 2048, 65536), 'disk_gib': (20, 16, 1024)}
    if not isinstance(vm, dict) or vm.keys() - limits.keys():
        raise ValueError('vm supports only cpus, memory_mib and disk_gib')
    for key, (default, minimum, maximum) in limits.items():
        value = vm.setdefault(key, default)
        if type(value) is not int or not minimum <= value <= maximum:
            raise ValueError(f'vm.{key} must be {minimum}..{maximum}')
    vm['disk_gib'] = disk_capacity(data)
    data['repo'] = str(repo)
    return data


def fingerprint(profile):
    settings = {key: profile[key] for key in ('docker', 'codex', 'tern')}
    settings['github_cli'] = profile['github_auth'] or profile.get('agent_proxy', {}).get('github', False)
    settings['packages'] = sorted(set(profile['packages']))
    settings['disk_gib'] = disk_capacity(profile)
    return hashlib.sha256(json.dumps(settings, sort_keys=True).encode()).hexdigest()


def legacy_base(profile):
    """Find a prepared old base using its saved worker environment, not today's source."""
    state = state_directory()
    candidates = {}
    for path in (state / 'instances').glob('*/profile.json'):
        try:
            saved = json.loads(path.read_text())
            if fingerprint(saved) != fingerprint(profile):
                continue
            key = (path.parent / 'image-definition.sha256').read_text().strip()
            if not re.fullmatch(r'[0-9a-f]{64}', key):
                continue
            pool = state / 'bases' / key
            image = (pool / 'base-image').resolve(strict=True)
            if image.parent != pool / 'base-images':
                continue
            if (image / 'dependencies.sha256').read_text().strip() != key:
                continue
            if not all((image / name).is_file() for name in ('rootfs.ext4', 'vmlinux', 'firecracker', 'jailer')):
                continue
            if (image / 'rootfs.ext4').stat().st_size != disk_capacity(profile) * 1024**3:
                continue
            candidates[image] = (pool / 'base-image').lstat().st_mtime_ns
        except (OSError, ValueError, KeyError, TypeError):
            continue
    return str(max(candidates, key=lambda image: (candidates[image], str(image)))) if candidates else ''


def shell(profile):
    values = {'repo': profile['repo']}
    values.update({key: str(int(profile[key])) for key in FLAGS})
    for mode in ('http', 'github'):
        values['proxy_' + mode] = str(int(profile.get('agent_proxy', {}).get(mode, False)))
    values.update({f'default_{key}': str(value) for key, value in profile['vm'].items()})
    return '\n'.join(f'{key}={shlex.quote(value)}' for key, value in values.items())


def main():
    profile = json.loads(Path(sys.argv[2]).read_text()) if len(sys.argv) > 2 else json.loads(os.environ['MICROVM_PROFILE'])
    action = sys.argv[1]
    if action == 'shell':
        print(shell(profile))
    elif action == 'proxy-enabled':
        print(int(any(profile.get('agent_proxy', {}).values())))
    elif action == 'fingerprint':
        print(fingerprint(profile))
    elif action == 'legacy-base':
        print(legacy_base(profile))
    elif action == 'packages':
        for package in profile['packages']:
            sys.stdout.buffer.write(package.encode() + b'\0')
    elif action == 'repositories':
        for name, path in profile['repositories'].items():
            sys.stdout.buffer.write(name.encode() + b'\0' + os.fsencode(path) + b'\0')
    elif action in ('base', 'setup'):
        print(profile['hooks'].get(action, ''))
    else:
        raise ValueError('unknown profile operation')


if __name__ == '__main__':
    try:
        main()
    except (ValueError, OSError, KeyError, subprocess.SubprocessError) as error:
        sys.exit(f'microvm: {error}')
