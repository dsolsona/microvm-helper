"""Validated repository profiles. Configuration never executes on the host."""
import hashlib
import json
import os
from pathlib import Path
import re
import shlex
import stat
import subprocess
import sys
import tomllib

FLAGS = ('docker', 'codex', 'tern', 'github_auth', 'codex_auth')
# Bump for guest OS/kernel/runtime, provisioning or sealing changes, never CLI edits.
BASE_IMAGE_VERSION = 1
DEFAULT = '''# Optional guest tools and host login transfer (all default to false).
packages = []
docker = false
codex = false
tern = false
github_auth = false
codex_auth = false

# Files whose changes require rebuilding this repo's prepared base.
dependencies = []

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
    known = set(FLAGS) | {'packages', 'dependencies', 'repositories', 'hooks', 'vm'}
    if unknown := data.keys() - known:
        raise ValueError('unknown configuration: ' + ', '.join(sorted(unknown)))
    for flag in FLAGS:
        value = data.setdefault(flag, False)
        if type(value) is not bool:
            raise ValueError(f'{flag} must be true or false')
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
    for value in dependencies:
        relative_file(repo, value)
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
    digest = hashlib.sha256()
    settings = {key: profile[key] for key in ('docker', 'codex', 'tern')}
    settings['github_cli'] = profile['github_auth']
    settings['packages'] = sorted(set(profile['packages']))
    settings['disk_gib'] = disk_capacity(profile)
    settings['image_version'] = BASE_IMAGE_VERSION
    digest.update(json.dumps(settings, sort_keys=True).encode())
    root = Path(profile['repo'])
    for name in sorted(set(profile['dependencies'])):
        path = relative_file(root, name)
        digest.update(name.encode() + b'\0' + path.read_bytes() + b'\0')
        digest.update(str(stat.S_IMODE(path.stat().st_mode)).encode())
    base_hook = profile['hooks'].get('base')
    if base_hook:
        digest.update(b'base-hook\0' + relative_file(root / '.microvm.d', base_hook).read_bytes() + b'\0')
    # Extra repositories can have any build system; conservatively fingerprint their snapshot.
    for label, source in sorted(profile['repositories'].items()) if base_hook else ():
        digest.update(label.encode() + b'\0' + git(source, 'rev-parse', 'HEAD').encode())
        paths = subprocess.check_output(['git', '-C', source, 'ls-files', '--cached',
                                         '--others', '--exclude-standard', '-z']).split(b'\0')
        for name in sorted(set(paths) - {b''}):
            path = Path(source) / os.fsdecode(name)
            digest.update(name + b'\0')
            if path.is_symlink():
                digest.update(os.fsencode(os.readlink(path)))
            elif path.is_file():
                digest.update(str(stat.S_IMODE(path.stat().st_mode)).encode() + b'\0')
                digest.update(path.read_bytes())
            else:
                digest.update(b'<absent>')
            digest.update(b'\0')
    return digest.hexdigest()


def shell(profile):
    values = {'repo': profile['repo']}
    values.update({key: str(int(profile[key])) for key in FLAGS})
    values.update({f'default_{key}': str(value) for key, value in profile['vm'].items()})
    return '\n'.join(f'{key}={shlex.quote(value)}' for key, value in values.items())


def main():
    profile = json.loads(Path(sys.argv[2]).read_text()) if len(sys.argv) > 2 else json.loads(os.environ['MICROVM_PROFILE'])
    action = sys.argv[1]
    if action == 'shell':
        print(shell(profile))
    elif action == 'fingerprint':
        print(fingerprint(profile))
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
