import json
import os
from pathlib import Path
import socket
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from microvm_helper import proxy, proxy_guest
from test_launcher import profile, shell


class ProxyTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.client = self.root / 'agent-proxy/client'
        self.client.mkdir(mode=0o700, parents=True)
        self.env = patch.dict(os.environ, XDG_CONFIG_HOME=tmp.name, MICROVM_AP='/usr/bin/true',
                              MICROVM_AGENT_PROXY='')
        self.env.start()
        self.addCleanup(self.env.stop)

    def file(self, name, contents):
        path = self.client / name
        path.write_bytes(contents)
        path.chmod(0o600)
        return path

    def test_selection_and_file_validation(self):
        self.file('http.addr', b'127.0.0.1:3128')
        self.file('github.addr', b'127.0.0.1:4497')
        self.file('github.password', b'ab' * 32)
        cert = self.file('github.pem', b'-----BEGIN CERTIFICATE-----\naA==\n-----END CERTIFICATE-----\n')
        self.file('operator.key', b'never')
        _, targets, files = proxy.client(['github'])
        self.assertEqual(targets, {'github': 4497})
        self.assertEqual(set(files), {'github.addr', 'github.pem', 'github.password'})
        self.assertEqual(files['github.addr'], '127.0.0.1:3134')
        cert.write_bytes(cert.read_bytes() + b'-----BEGIN PRIVATE KEY-----')
        with self.assertRaises(ValueError):
            proxy.client(['github'])
        self.assertEqual(proxy.client(['http'])[1:], ({'http': 3128}, {}))
        for bad in (b'localhost:3128', b'0.0.0.0:80', b'127.0.0.1:22\n', b'127.0.0.1:65536',
                    b'127.0.0.1:0', b'http://127.0.0.1:80', b'127.0.0.1:2 -R 2'):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                self.file('http.addr', bad)
                proxy.client(['http'])
        path = self.file('http.addr', b'127.0.0.1:3128')
        path.chmod(0o644)
        with self.assertRaises(ValueError):
            proxy.client(['http'])
        path.unlink()
        path.symlink_to('github.addr')
        with self.assertRaises(OSError):
            proxy.client(['http'])

    def test_untrusted_listener_receives_no_secrets(self):
        with socket.socket() as fake:
            fake.bind(('127.0.0.1', 0))
            fake.listen()
            with self.assertRaisesRegex(ValueError, 'managed ap'):
                proxy.gateway(Path('/usr/bin/true'), {'github': fake.getsockname()[1]},
                              {'github.password': 'secret'})
            with fake.accept()[0] as conn:
                self.assertEqual(conn.recv(100), b'')

    def test_stale_socket_and_foreign_files(self):
        tunnel = proxy.Tunnel(self.root)
        with socket.socket(socket.AF_UNIX) as sock:
            sock.bind(str(tunnel.path))
            sock.listen()
            with self.assertRaisesRegex(ValueError, 'unrecognized'):
                tunnel.stop()
            self.assertTrue(tunnel.path.exists())
        tunnel.stop()
        self.assertFalse(tunnel.path.exists())
        tunnel.path.symlink_to(self.client)
        with self.assertRaises(ValueError):
            tunnel.stop()
        with self.assertRaises(SystemExit):
            proxy_guest.write(tunnel.path, b'unsafe', 0o600)
        self.assertTrue(tunnel.path.is_symlink())

    def test_launcher_lifecycle_approval_saved_profile_and_failure(self):
        settings = profile(self.root, agent_proxy=dict(http=True, github=True))
        for approval in ('', 'other:http,github', 'worker:http'):
            os.environ['MICROVM_AGENT_PROXY'] = approval
            result = shell('main setup worker', self.root, settings)
            self.assertIn('MICROVM_AGENT_PROXY=worker:http,github', result.stderr)
            self.assertFalse((self.root / 'state').exists())
        os.environ['MICROVM_AGENT_PROXY'] = 'worker:http,github'
        state = self.root / 'state/instances/worker'
        program = '''check() { :; }
select_base() { image_pool=$repo/pool; }
reserve_network() { :; }
clone_image() { echo clone; }
copy_checkout() { echo checkout; }
start() { echo boot; }
proxy_command() {
    echo "$1"
    if [[ $1 == connect ]]; then touch "$state/proxy-starting"; fi
}
run_hook() { echo hook; return "${HOOK_STATUS:-0}"; }
open_shell() { echo shell; }
'''
        (self.root / 'pool/base-image').mkdir(parents=True)
        result = shell(program + 'HOOK_STATUS=42; main setup worker', self.root, settings)
        self.assertEqual(result.returncode, 42, result.stderr)
        self.assertIn('checkout\nconnect\nhook\nstop', result.stdout)
        self.assertFalse((state / 'ready').exists())
        self.assertEqual(json.loads((state / 'profile.json').read_text()), settings)
        for action in ('setup', 'setup', 'start', 'run', 'ssh'):
            result = shell(program + f'main {action} worker', self.root)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout.splitlines().count('connect'), 1)
            self.assertFalse((state / 'proxy-starting').exists())
        result = shell(program + 'main base worker', self.root)
        self.assertIn('cannot seal', result.stderr)
        os.environ.pop('MICROVM_AGENT_PROXY')
        result = shell('main status worker', self.root)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('unavailable', result.stdout)
        result = shell('network_down() { :; }; main stop worker', self.root)
        self.assertEqual(result.returncode, 0, result.stderr)

    def listen(self):
        sock = socket.socket()
        sock.bind(('127.0.0.1', 0))
        sock.listen()
        self.addCleanup(sock.close)
        port = sock.getsockname()[1]
        (self.root / 'listener').write_text(f'0100007F:{port:04X} {os.fstat(sock.fileno()).st_ino}\n')
        return sock

    def test_wrapper_arguments_signals_and_environment(self):
        listener = self.listen()
        with patch.object(proxy_guest, 'ROOT', self.root):
            wrapper = self.file('gh', proxy_guest.wrapper('gh'))
        wrapper.chmod(0o700)
        fake = self.root / 'ap'
        fake.write_text('''#!/bin/sh
test "$1" = gh && test "$2" = 'a b' && test "$3" = '' && test "$4" = '-*' || exit 1
test -z "$AP_PROXY$AP_CA$AP_CONFIG$AP_CLOUD_PASSWORD" || exit 2
test "$(command -v git)" = /usr/bin/git || exit 3
if test "$5" = signal; then kill -TERM $$; fi
exit 42
''')
        fake.chmod(0o700)
        for arg, status in [('normal', 42), ('signal', -15)]:
            result = subprocess.run([wrapper, 'a b', '', '-*', arg],
                                    env=dict(PATH=str(self.client), AP_PROXY='bad', AP_CA='bad'))
            self.assertEqual(result.returncode, status)

        listener.close()
        result = subprocess.run([wrapper, 'a b', '', '-*', 'normal'], capture_output=True)
        self.assertIn(b'forward unavailable', result.stderr)

    @unittest.skipUnless(os.getenv('MICROVM_TEST_AP'), 'set MICROVM_TEST_AP to a disposable ap binary')
    def test_real_ap(self):
        self.listen()
        binary = Path(os.environ['MICROVM_TEST_AP'])
        with socket.socket() as sock:
            sock.bind(('127.0.0.1', 0))
            port = sock.getsockname()[1]
        env = dict(HOME=str(self.root), XDG_CONFIG_HOME=str(self.root / 'config'),
                   PATH='/usr/bin:/bin', MICROVM_AP=str(binary))
        (self.root / 'config.yaml').write_text(f'''version: 3
http:
  listen: 127.0.0.1:{port}
  mode: allowlist
  allow: [example.com]
''')
        def ap(*args):
            subprocess.run([binary, *args], env=env, cwd=self.root, check=True, timeout=10)
        ap('init')
        ap('start')
        try:
            with patch.dict(os.environ, env, clear=True):
                proxy.gateway(*proxy.client(['http']))
        finally:
            ap('stop')
        self.file('github.addr', b'127.0.0.1:3134')
        self.file('github.pem', b'unused for local commands')
        self.file('github.password', b'ab' * 32)
        (self.root / 'ap').symlink_to(binary)
        with patch.multiple(proxy_guest, ROOT=self.root, CLIENT=self.client):
            for tool in ('git', 'gh'):
                path = self.root / tool
                path.write_bytes(proxy_guest.wrapper(tool))
                path.chmod(0o700)
        env.update(PATH=str(self.root) + ':/usr/bin:/bin', GH_TOKEN='ambient', AP_PROXY='bad',
                   GIT_AUTHOR_NAME='Test', GIT_AUTHOR_EMAIL='test@example.invalid',
                   GIT_COMMITTER_NAME='Test', GIT_COMMITTER_EMAIL='test@example.invalid')
        for args in (['init', '-q'], ['commit', '--allow-empty', '-qm', 'a b'], ['status', '--short']):
            subprocess.run(['git', *args], cwd=self.root, env=env, check=True,
                           timeout=5, capture_output=True)
        # Execute a disposable stand-in for gh through the real ap lookup.
        gh = self.root / 'gh'
        tools = self.root / 'stock'
        tools.mkdir()
        gh.write_bytes(gh.read_bytes().replace(b'PATH=/usr/bin:', f'PATH={tools}:/usr/bin:'.encode()))
        stock = tools / 'gh'
        stock.write_text('''#!/bin/sh
test "$GH_TOKEN" = placeholder && test "$1" = 'a b' && git --version >/dev/null && exit 42
exit 1
''')
        stock.chmod(0o700)
        self.assertEqual(subprocess.run([gh, 'a b'], env=env, timeout=5).returncode, 42)
