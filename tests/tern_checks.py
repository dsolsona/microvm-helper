#!/usr/bin/env python3
"""Focused native Tern worker checks; external programs use private fixtures."""
import contextlib
import copy
import importlib.util
import io
import json
import os
from pathlib import Path
import subprocess
import tempfile
import sys
from unittest.mock import patch

root = Path(__file__).resolve().parent.parent
launcher = root / 'microvm_helper/launcher.sh'

def load(name, filename):
    spec = importlib.util.spec_from_file_location(name, root / 'microvm_helper' / filename)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module

host = load('firecracker_tern', 'tern.py')
guest = load('firecracker_tern_guest', 'tern_guest.py')

# First use owns one key, without accessing personal keys or an SSH agent.
with tempfile.TemporaryDirectory(prefix='microvm tern clés ') as directory:
    home = Path(directory)
    ssh = home / '.ssh'
    ssh.mkdir(mode=0o700)
    tools = home / 'tools'
    tools.mkdir()
    tern = tools / 'tern'
    tern.write_text('#!/bin/sh\nprintf "Tern — a multiplexing terminal\\n"\n')
    tern.chmod(0o700)
    agent = tools / 'ssh-add'
    agent.write_text('#!/bin/sh\ntouch "$HOME/agent-accessed"\nexit 91\n')
    agent.chmod(0o700)
    private = ssh / 'id_ed25519'
    subprocess.run(['ssh-keygen', '-q', '-t', 'ed25519', '-N', 'fixture-passphrase',
                    '-f', str(private)], check=True, timeout=10)
    personal = private.read_bytes()
    config = ssh / 'config'
    previous_config = f'# Personal settings\nHost *\n  IdentityFile "{private}"\n  ServerAliveInterval 25\n'
    config.write_text(previous_config)
    with patch.dict(os.environ, HOME=str(home), PATH=str(tools) + os.pathsep + os.environ['PATH']):
        launches = [subprocess.Popen([sys.executable, str(root / 'microvm_helper/tern.py'), 'check'],
                    text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE) for _ in range(4)]
        for launch in launches:
            stdout, stderr = launch.communicate(timeout=15)
            assert launch.returncode == 0, stderr
        dedicated = ssh / 'microvm-firecracker/id_ed25519'
        key_bytes = dedicated.read_bytes()
        assert dedicated.stat().st_mode & 0o777 == 0o600
        assert dedicated.parent.stat().st_mode & 0o777 == 0o700
        public = subprocess.check_output(['ssh-keygen', '-y', '-P', '', '-f', str(dedicated)], text=True)
        assert host.prepare_identity() == public
        assert private.read_bytes() == personal, 'personal key was changed'
        assert not (home / 'agent-accessed').exists(), 'personal agent was accessed'
        configured = config.read_text()
        assert configured.endswith(previous_config), 'personal SSH configuration was changed'
        assert (dedicated.parent / 'ssh-config.before').read_text() == previous_config
        host.check()
        assert dedicated.read_bytes() == key_bytes and config.read_text() == configured, 'setup was not idempotent'

        def ssh_options(address):
            result = subprocess.run(['ssh', '-G', '-F', str(config), address],
                                    text=True, capture_output=True, check=True, timeout=5)
            return [line.split(' ', 1) for line in result.stdout.splitlines()]

        for address in ('192.168.224.2', '192.168.239.254'):
            options = ssh_options(address)
            assert ['identityfile', str(dedicated)] in options, [row for row in options if row[0] in ('identityfile', 'identityagent')]
            assert ['identityagent', 'none'] in options
            assert ['serveraliveinterval', '25'] in options
        assert ['identityfile', str(dedicated)] not in ssh_options('203.0.113.1')

        dedicated.unlink()
        try:
            host.check()
        except RuntimeError as error:
            assert 'missing' in str(error)
        else:
            raise AssertionError('a missing private key silently rotated the identity')
        assert not dedicated.exists()
        dedicated.write_bytes(key_bytes)
        dedicated.write_text('broken managed key\n')
        try:
            host.check()
        except subprocess.CalledProcessError:
            pass
        else:
            raise AssertionError('an unreadable managed key was silently replaced')
        assert dedicated.read_text() == 'broken managed key\n'
        dedicated.write_bytes(key_bytes)
        config.unlink()
        target = home / 'personal-config'
        target.write_text(previous_config)
        config.symlink_to(target)
        try:
            host.check()
        except RuntimeError as error:
            assert 'symlink' in str(error)
        else:
            raise AssertionError('a symlinked personal config was replaced')
        assert target.read_text() == previous_config

for address in ('dev@192.168.224.14', 'dev@192.168.225.2:8376'):
    host.validate_address(address)
for address in ('root@192.168.224.14', 'dev@127.0.0.1', 'dev@8.8.8.8',
                'dev@192.168.224.14;touch /tmp/injected', 'dev@192.168.224.14:22'):
    try:
        host.validate_address(address)
    except ValueError:
        pass
    else:
        raise AssertionError(f'unsafe worker address accepted: {address}')

def listing(live=True, exited=None, name='worker-one'):
    return {'sessions': [{'name': name, 'tabs': [{'blocks': [{'live': live, 'exited': exited}]}]}]}

assert guest.active(listing(), 'worker-one')
assert guest.active(listing(name='other'))
assert not guest.active(listing(name='other'), 'worker-one')
assert not guest.active(listing(False, 0), 'worker-one')
for malformed in ({}, {'sessions': None}, {'sessions': [{'name': 'codex'}]}):
    try:
        guest.active(malformed, 'codex')
    except (ValueError, KeyError, TypeError):
        pass
    else:
        raise AssertionError('unknown terminal state was treated as idle')

with tempfile.TemporaryDirectory(prefix='microvm-tern-guest-') as directory:
    folder = Path(directory)
    (folder / 'session.sock').touch()
    (folder / 'sessions.json').write_text(json.dumps(listing(False, 0)))
    native = folder / 'tern'
    native.write_text('''#!/usr/bin/env python3
import json, os, sys
from pathlib import Path
folder = Path(__file__).parent
args = sys.argv[1:]
if args == ['ls', '--json']:
 print((folder / 'sessions.json').read_text())
elif args[:1] == ['process']:
 print((folder / 'process.json').read_text())
else:
 with open(folder / 'native-calls', 'a') as log:
  log.write(json.dumps(args) + '\\n')
 if args[:2] == ['kill', 'session']:
  (folder / 'sessions.json').write_text(json.dumps({'sessions': [{'name': args[2], 'tabs': []}]}))
 elif args[:1] == ['rename']:
  data = json.loads((folder / 'sessions.json').read_text())
  for session in data['sessions']:
   if session['name'] == args[1]:
    session['name'] = args[2]
  (folder / 'sessions.json').write_text(json.dumps(data))
 elif args[:2] == ['new', 'session']:
  if any(s['name'] == args[2] for s in json.loads((folder / 'sessions.json').read_text())['sessions']):
   sys.exit('session name is already used')
 if args[:2] in (['new', 'session'], ['new', 'tab']):
  child = None if os.environ.get('TERN_TEST_START_FAIL') else {'pid': 123, 'name': 'codex'}
  (folder / 'process.json').write_text(json.dumps({'child': child}))
  print('3')
''')
    native.chmod(0o700)
    guest.RUNTIME = guest.STATE = str(folder)
    guest.SESSION_NAME = 'worker-one'
    guest.PROMPT_USED = folder / 'prompt.used'
    previous = sys.argv
    try:
        sys.argv = ['session.py', 'launch']
        assert guest.main() == 0
        calls = [json.loads(line) for line in (folder / 'native-calls').read_text().splitlines()]
        assert calls[0] == ['kill', 'session', 'worker-one']
        assert calls[1] == ['new', 'tab', 'worker-one', '--cwd', '/home/dev/workspace/.worktrees/codex',
                            '--keep-open', '--', '/home/dev/.codex/microvm-run']
        before = (folder / 'native-calls').read_text()
        for state in (listing(), {}):
            (folder / 'sessions.json').write_text(json.dumps(state))
            try:
                guest.main()
            except (RuntimeError, KeyError):
                pass
            else:
                raise AssertionError('active or unknown state allowed another task')
            assert (folder / 'native-calls').read_text() == before
        restored = listing()
        restored['sessions'][0]['tabs'][0]['blocks'][0].update(
            id=3, program='/bin/bash', args=['-l'], command='/home/dev/.codex/microvm-run')
        (folder / 'sessions.json').write_text(json.dumps(restored))
        shell = {'pid': os.getpid(), 'name': 'bash'}
        (folder / 'process.json').write_text(json.dumps({'child': shell, 'foreground': {'pid': os.getpid() + 1}}))
        sys.argv = ['session.py', 'restore']
        assert guest.main() == 0
        assert (folder / 'native-calls').read_text() == before, 'foreground work was replaced'
        (folder / 'process.json').write_text(json.dumps({'child': shell, 'foreground': shell}))
        background = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(10)'])
        try:
            warning = io.StringIO()
            with contextlib.redirect_stderr(warning):
                assert guest.main() == 0, 'protected work blocked reconnection'
            assert 'background work' in warning.getvalue()
            assert (folder / 'native-calls').read_text() == before
            assert not guest.PROMPT_USED.exists(), 'protected restore consumed the task'
        finally:
            background.terminate()
            background.wait(timeout=5)
        multiple = copy.deepcopy(restored)
        multiple['sessions'][0]['tabs'][0]['blocks'].append({'live': True, 'exited': None})
        (folder / 'sessions.json').write_text(json.dumps(multiple))
        warning = io.StringIO()
        with contextlib.redirect_stderr(warning):
            assert guest.main() == 0, 'extra panes blocked reconnection'
        assert 'other panes' in warning.getvalue()
        assert (folder / 'native-calls').read_text() == before
        assert not guest.PROMPT_USED.exists()
        (folder / 'sessions.json').write_text(json.dumps(restored))
        (folder / 'process.json').write_text('{}')
        try:
            guest.main()
        except KeyError:
            pass
        else:
            raise AssertionError('unknown restored process allowed replacement')
        assert (folder / 'native-calls').read_text() == before
        (folder / 'process.json').write_text(json.dumps({'child': shell, 'foreground': shell}))
        assert guest.main() == 0
        calls = [json.loads(line) for line in (folder / 'native-calls').read_text().splitlines()]
        assert calls[-1] == ['kill', 'session', 'worker-one'], 'restored login shell was mistaken for Codex'
        assert len(calls) == len(before.splitlines()) + 1, 'restore launched Codex before prompt selection'
        assert not guest.active(json.loads((folder / 'sessions.json').read_text()))
        assert guest.PROMPT_USED.exists(), 'restoring a shell could replay the initial task'
        (folder / 'sessions.json').write_text(json.dumps(listing(False, 0)))
        sys.argv = ['session.py', 'launch']
        os.environ['TERN_TEST_START_FAIL'] = '1'
        try:
            guest.main()
        except RuntimeError as error:
            assert 'exited before startup' in str(error)
        else:
            raise AssertionError('a dead Codex pane was reported as started')
        finally:
            del os.environ['TERN_TEST_START_FAIL']
        # A fresh daemon must create a session using the VM name.
        (folder / 'sessions.json').write_text(json.dumps({'sessions': []}))
        assert guest.main() == 0
        calls = [json.loads(line) for line in (folder / 'native-calls').read_text().splitlines()]
        assert calls[-1][:3] == ['new', 'session', 'worker-one']
        # Reconnecting renames the old session without replacing its live process.
        legacy = listing(name='codex')
        (folder / 'sessions.json').write_text(json.dumps(legacy))
        before = len(calls)
        sys.argv = ['session.py', 'status', 'codex']
        assert guest.main() == 0
        calls = [json.loads(line) for line in (folder / 'native-calls').read_text().splitlines()]
        assert calls[before:] == [['rename', 'codex', 'worker-one']]
        legacy['sessions'][0]['name'] = 'worker-one'
        assert json.loads((folder / 'sessions.json').read_text()) == legacy
        assert guest.main() == 0
        assert len((folder / 'native-calls').read_text().splitlines()) == len(calls), 'reconnection repeated the rename'
        # An ambiguous name must preserve both sessions rather than replace one.
        collision = {'sessions': listing()['sessions'] + listing(name='codex')['sessions']}
        (folder / 'sessions.json').write_text(json.dumps(collision))
        try:
            guest.main()
        except RuntimeError:
            pass
        else:
            raise AssertionError('conflicting worker sessions were silently adopted')
        assert json.loads((folder / 'sessions.json').read_text()) == collision
        assert len((folder / 'native-calls').read_text().splitlines()) == len(calls)
    finally:
        sys.argv = previous

with tempfile.TemporaryDirectory(prefix='microvm-tern-') as directory:
    folder = Path(directory)
    fake = folder / 'tern'
    fake.write_text('''#!/usr/bin/env python3
import json, os, re, sys
from pathlib import Path
args = sys.argv[1:]
with open(os.environ['TERN_TEST_LOG'], 'a') as log:
 log.write(json.dumps(args) + '\\n')
if args == ['--help']:
 print('Tern — a multiplexing terminal')
elif args == ['--version']:
 print('tern 0.9.16 (fixture)')
elif args == ['inspect', '--json']:
 print(json.dumps({'clients': [{'kind': 'window', 'window': ''}]}))
elif args[:2] == ['remote', 'trust']:
 pass
elif args[:2] == ['remote', 'forget']:
 pass
elif args[:3] == ['ctl', 'carly', 'lua']:
 assert '\\n' not in args[3], 'control transport is one command per line'
 script = json.loads(args[3])
 path = json.loads(re.search(r'local result_path = ("(?:[^"\\\\]|\\\\.)*")', script)[1])
 Path(path).write_text(json.dumps({'ok': not bool(os.environ.get('TERN_TEST_FAIL')), 'error': 'fixture connection refused'}))
 print('{"ok":true}')
elif args[:2] == ['new', 'session']:
 import subprocess
 sys.exit(subprocess.run(args[args.index('--') + 1:]).returncode)
else:
 sys.exit(91)
''')
    fake.chmod(0o700)
    log = folder / 'commands.jsonl'
    original = os.environ.copy()
    os.environ.update(PATH=str(folder) + os.pathsep + os.environ['PATH'],
                      TERN_TEST_LOG=str(log), TERN_PANE='5', TERN_PANE_SOCKET='fixture',
                      TERN_CONFIG_DIR=str(folder / 'config'))
    try:
        host.connect('dev@192.168.224.14', 'SHA256:' + 'A' * 43)
        commands = [json.loads(line) for line in log.read_text().splitlines()]
        assert ['remote', 'trust', 'dev@192.168.224.14', 'SHA256:' + 'A' * 43] in commands
        lua = json.loads(next(c[3] for c in commands if c[:3] == ['ctl', 'carly', 'lua']))
        assert 'cx.hosts:add(address)' in lua and 'cx.hosts:switch(address)' in lua
        os.environ['TERN_TEST_FAIL'] = '1'
        try:
            host.connect('dev@192.168.224.14', 'SHA256:' + 'A' * 43)
        except RuntimeError as error:
            assert 'fixture connection refused' in str(error)
        else:
            raise AssertionError('connect command acceptance was mistaken for a successful connection')
        del os.environ['TERN_TEST_FAIL']
        del os.environ['TERN_PANE']
        del os.environ['TERN_PANE_SOCKET']
        host.connect('dev@192.168.224.18', 'SHA256:' + 'B' * 43)
        commands = [json.loads(line) for line in log.read_text().splitlines()]
        assert any(c[:2] == ['new', 'session'] and '--end-on-success' in c for c in commands)
        host.forget('dev@192.168.224.18', 'SHA256:' + 'B' * 43)
        commands = [json.loads(line) for line in log.read_text().splitlines()]
        forgotten = commands.index(['remote', 'forget', 'dev@192.168.224.18'])
        disconnected = next(i for i, c in enumerate(commands)
                            if c[:3] == ['ctl', 'carly', 'lua'] and 'cx.hosts:disconnect(address)' in json.loads(c[3]))
        assert forgotten < disconnected, 'forget trust before disconnecting the live host'
        pins = folder / 'config/known_hosts'
        pins.parent.mkdir()
        other = '192.168.224.14:8376 SHA256:' + 'C' * 43 + '\n'
        own = '192.168.224.18:8376 SHA256:' + 'B' * 43 + '\n'
        pins.write_text(other + own)
        host.forget('dev@192.168.224.18', 'SHA256:' + 'B' * 43)
        assert pins.read_text() == other, 'deletion left its pin or removed another host pin'
        assert pins.stat().st_mode & 0o777 == 0o600
        pins.write_text(other + own)
        before = log.read_text()
        try:
            host.forget('dev@192.168.224.18', 'SHA256:' + 'D' * 43)
        except RuntimeError:
            pass
        else:
            raise AssertionError('deletion removed a changed identity')
        assert pins.read_text() == other + own and log.read_text() == before
    finally:
        os.environ.clear()
        os.environ.update(original)

print('Firecracker Tern checks passed')
