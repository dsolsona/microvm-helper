import base64
from concurrent.futures import ThreadPoolExecutor
import json
import os
from pathlib import Path
import shutil
import socket
import ssl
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

    @unittest.skipUnless(shutil.which('openssl'), 'needs openssl to create a throwaway leaf')
    def test_github_connect_stops_after_local_tls(self):
        cert = self.root / 'cert'
        key = self.root / 'key'
        subprocess.run(['openssl', 'req', '-x509', '-newkey', 'ec', '-pkeyopt',
                        'ec_paramgen_curve:P-256', '-nodes', '-days', '1', '-subj', '/CN=fixture',
                        '-addext', 'subjectAltName=DNS:github.com,DNS:api.github.com',
                        '-addext', 'basicConstraints=CA:FALSE', '-out', cert, '-keyout', key],
                       check=True, capture_output=True)
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        # The probe closes after the handshake. Avoid racing TLS 1.3 ticket
        # writes against that close so recv still checks for application data.
        ctx.num_tickets = 0
        ctx.load_cert_chain(cert, key)
        listener = self.listen()
        listener.settimeout(5)
        password = 'ab' * 32

        def serve():
            with listener.accept()[0] as conn:
                conn.settimeout(5)
                with conn.makefile('rb') as stream:
                    def headers():
                        lines = []
                        while (line := stream.readline()) not in (b'', b'\r\n'):
                            lines.append(line)
                        return b''.join(lines)
                    self.assertNotIn(b'Authorization', headers())
                    conn.sendall(b'HTTP/1.1 407 Proxy Authentication Required\r\nContent-Length: 0\r\n'
                                 b'Proxy-Authenticate: Basic realm="agent-proxy"\r\n\r\n')
                    request = headers()
                    self.assertIn(b'CONNECT github.com:443 HTTP/1.1', request)
                    self.assertIn(base64.b64encode(('ap:' + password).encode()), request)
                    conn.sendall(b'HTTP/1.1 200 OK\r\n\r\n')
                    with ctx.wrap_socket(conn, server_side=True) as tls:
                        self.assertEqual(tls.recv(1), b'')

        with ThreadPoolExecutor(1) as pool, patch.object(proxy, 'daemon_owns', return_value=True):
            result = pool.submit(serve)
            proxy.gateway(None, {'github': listener.getsockname()[1]},
                          {'github.pem': cert.read_text(), 'github.password': password})
            result.result(timeout=5)

    def test_http_environment_and_codex_runner(self):
        env = self.root / 'proxy.sh'
        with patch.object(proxy_guest, 'ENV', env), patch.object(proxy_guest, 'listeners'), \
                patch.object(proxy_guest.os, 'fchown'):
            proxy_guest.install({'http': 3128}, {}, b'')
        (self.root / '.codex').mkdir()
        (self.root / '.microvm.d').mkdir()
        hook = self.root / '.microvm.d/setup.sh'
        hook.write_text('''test "$http_proxy" = http://127.0.0.1:3128
test "$https_proxy" = "$HTTP_PROXY" && test "$HTTPS_PROXY" = "$HTTP_PROXY"
test "$NO_PROXY" = "$no_proxy" && test "$no_proxy" = localhost,127.0.0.1,::1
echo setup-ok
''')
        for tern in (False, True):
            marker = self.root / '.codex/microvm-terminal-tern'
            if tern:
                marker.touch()
            settings = profile(self.root, agent_proxy=dict(http=True), hooks=dict(setup='setup.sh'),
                               codex=True, tern=tern)
            result = shell(r'''restore_tern_agent() { :; }
ssh_guest() {
    if [[ $2 == 'if test '* ]]; then return 1; fi
    if [[ $2 == bash ]]; then
        local script
        script=$(cat)
        script=${script//\/home\/dev/$repo}
        script=${script//\/etc\/profile.d\/microvm-proxy.sh/$repo/proxy.sh}
        shift 4
        SCRIPT=$script bash -c 'tmux() { :; }; python3() { :; }; eval "$SCRIPT"' test "$@"
        return
    fi
    local cmd=${2//\/etc\/profile.d\/microvm-proxy.sh/$repo/proxy.sh}
    cmd=${cmd//\/home\/dev\/workspace\/.worktrees\/codex/$repo}
    cmd=${cmd//\/home\/dev/$repo}
    bash -c "$cmd"
}
run_hook setup
launch_agent
''', self.root, settings)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn('setup-ok', result.stdout)
            runner = self.root / '.codex/microvm-run'
            fake = self.root / 'codex'
            fake.write_text('#!/bin/sh\nset -e\n' + hook.read_text())
            fake.chmod(0o700)
            result = subprocess.run([runner], capture_output=True, text=True, timeout=5,
                                    env=dict(HOME=str(self.root), PATH=f'{self.root}:/usr/bin:/bin'))
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout, 'setup-ok\n')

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
        tunnel.pidfile.write_text(str(os.getpid()))
        tunnel.stop()
        self.assertFalse(tunnel.pidfile.exists())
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
        result = shell('main setup', self.root, settings)
        self.assertIn('explicit worker NAME', result.stderr)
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

    def test_worker_and_seed_role_cannot_be_interchanged(self):
        settings = profile(self.root, agent_proxy=dict(github=True))
        program = '''check() { :; }
select_base() { image_pool=$repo/pool; }
reserve_network() { :; }
network_down() { :; }
start() { echo boot; }
prepare_base() { echo sealed; }
proxy_command() { echo "proxy-$1"; }
'''
        worker = self.root / 'state/instances/worker'
        worker.mkdir(parents=True)
        (worker / 'profile.json').write_text(json.dumps(settings))
        (worker / 'ready').touch()
        # A missing optional marker must not let a worker into the base pool.
        result = shell(program + 'main base worker', self.root)
        self.assertNotIn('sealed', result.stdout)
        self.assertNotEqual(result.returncode, 0)
        result = shell(program + 'main stop worker', self.root)
        self.assertIn('proxy-stop', result.stdout)
        result = shell(program + 'main base seed', self.root, settings)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn('proxy-', result.stdout)
        os.environ['MICROVM_AGENT_PROXY'] = 'seed:github'
        for action in ('start', 'setup', 'ssh', 'run', 'codex'):
            result = shell(program + f'main {action} seed', self.root)
            self.assertNotEqual(result.returncode, 0)
            self.assertNotIn('proxy-', result.stdout)

    def test_failed_partial_worker_cannot_skip_setup(self):
        settings = profile(self.root, agent_proxy=dict(github=True))
        state = self.root / 'state/instances/partial'
        state.mkdir(parents=True)
        (state / 'profile.json').write_text(json.dumps(settings))
        (state / 'proxy-worker').touch()
        os.environ['MICROVM_AGENT_PROXY'] = 'partial:github'
        result = shell('''check() { :; }
start() { echo boot; }
proxy_command() { echo transfer; }
main start partial''', self.root)
        self.assertNotIn('transfer', result.stdout)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('setup', result.stderr)

    def test_missing_profile_does_not_adopt_an_existing_guest(self):
        os.environ['MICROVM_AGENT_PROXY'] = 'old:github'
        state = self.root / 'state/instances/old'
        state.mkdir(parents=True)
        (state / 'ready').touch()
        program = '''check() { :; }
reserve_network() { :; }
start() { echo boot; }
proxy_command() { echo transfer; }
open_shell() { :; }
'''
        result = shell(program + 'main run old', self.root,
                       profile(self.root, agent_proxy=dict(github=True)))
        self.assertNotIn('transfer', result.stdout)
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse((state / 'profile.json').exists())
        (state / 'proxy-worker').touch()
        result = shell(program + 'main run old', self.root)
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse((state / 'profile.json').exists())

    def listen(self):
        sock = socket.socket()
        sock.bind(('127.0.0.1', 0))
        sock.listen()
        self.addCleanup(sock.close)
        port = sock.getsockname()[1]
        (self.root / 'listener').write_text(f'0100007F:{port:04X} {os.fstat(sock.fileno()).st_ino} 127.0.0.1:{port}\n')
        return sock

    def test_guest_install_and_refresh(self):
        listener = self.listen()
        port = listener.getsockname()[1]
        client = self.root / 'runtime'
        tools = self.root / 'tools'
        tools.mkdir()
        managed = self.root / 'managed'
        files = {'github.addr': f'127.0.0.1:{port}', 'github.pem': 'public',
                 'github.password': 'ab' * 32}
        # Use the test uid for root-owned paths. Exercise the actual directory
        # creation, chown, atomic replacement and credential refresh operations.
        directory, write = proxy_guest.directory, proxy_guest.write

        def mkdir(path, uid=0, mode=0o755):
            directory(path, os.getuid(), mode)

        def save(path, data, mode, uid=0, managed=False):
            write(path, data, mode, os.getuid(), managed)

        with patch.multiple(proxy_guest, ROOT=managed, CLIENT=client, BIN=tools,
                            directory=mkdir, write=save), \
                patch.object(proxy_guest, 'listeners', return_value={port: os.fstat(listener.fileno()).st_ino}), \
                patch.object(proxy_guest.pwd, 'getpwnam', return_value=proxy_guest.pwd.getpwuid(os.getuid())), \
                patch.object(subprocess, 'run') as run:
            proxy_guest.install({'github': port}, files, b'fixture')
            files['github.password'] = 'cd' * 32
            proxy_guest.install({'github': port}, files, b'')
            self.assertEqual(run.call_count, 4)
            self.assertEqual((managed / 'ap').read_bytes(), b'fixture')
            self.assertEqual({p.name for p in tools.iterdir()}, {'git', 'gh'})
            self.assertEqual(client.stat().st_mode & 0o777, 0o700)
            self.assertEqual({p.name for p in client.iterdir()}, set(files))
            for name, contents in files.items():
                self.assertEqual((client / name).read_text(), contents)
                self.assertEqual((client / name).stat().st_mode & 0o777, 0o600)
            (client / 'github.password').unlink()
            (client / 'github.password').symlink_to(managed / 'ap')
            with self.assertRaises(SystemExit):
                proxy_guest.install({'github': port}, files, b'')
            self.assertEqual((managed / 'ap').read_bytes(), b'fixture')

    def test_wrapper_arguments_signals_and_environment(self):
        listener = self.listen()
        self.file('github.addr', f'127.0.0.1:{listener.getsockname()[1]}'.encode())
        with patch.multiple(proxy_guest, ROOT=self.root, CLIENT=self.client):
            wrapper = self.file('gh', proxy_guest.wrapper('gh').replace(b'/usr/bin/gh', b'/usr/bin/true'))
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
        listener = self.listen()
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
        addr = self.file('github.addr', f'127.0.0.1:{listener.getsockname()[1]}'.encode())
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
        # Exercise real ap git for a transport command without dialing a remote.
        remote = 'https://github.com/owner/repo'
        self.assertEqual(subprocess.check_output(['git', '-C', self.root, 'ls-remote', '--get-url', remote],
                                                env=env, timeout=5, text=True).strip(), remote)
        with self.subTest('local clone'):
            clone = self.root / 'clone'
            result = subprocess.run(['git', 'clone', self.root, clone], cwd=self.root,
                                    env=env, timeout=5, capture_output=True)
            self.assertEqual(result.returncode, 0)
            self.assertTrue((clone / '.git').is_dir())
        with self.subTest('alternate index'):
            (self.root / 'sample').write_text('worktree')
            alternate = self.root / 'alternate'
            subprocess.run(['git', 'add', 'sample'], env=dict(env, GIT_INDEX_FILE=str(alternate)),
                           cwd=self.root, check=True, timeout=5)
            self.assertTrue(alternate.is_file())
            self.assertEqual(subprocess.check_output(['/usr/bin/git', 'ls-files'], env=env, cwd=self.root), b'')
        with self.subTest('address must match the verified listener'):
            addr.write_bytes(b'127.0.0.1:1')
            result = subprocess.run(['git', 'ls-remote', '--get-url', 'https://github.com/owner/repo'],
                                    cwd=self.root, env=env, capture_output=True, timeout=5)
            addr.write_bytes(f'127.0.0.1:{listener.getsockname()[1]}'.encode())
            self.assertNotEqual(result.returncode, 0)
        # Execute a disposable stand-in for gh through the real ap lookup.
        gh = self.root / 'gh'
        tools = self.root / 'stock'
        tools.mkdir()
        stock = tools / 'gh'
        gh.write_bytes(gh.read_bytes().replace(b'PATH=/usr/bin:', f'PATH={tools}:/usr/bin:'.encode())
                       .replace(b'/usr/bin/gh', os.fsencode(stock)))
        stock.write_text('''#!/bin/sh
test "$GH_TOKEN" = placeholder && test "$1" = 'a b' && git --version >/dev/null && exit 42
exit 1
''')
        stock.chmod(0o700)
        self.assertEqual(subprocess.run([gh, 'a b'], env=env, timeout=5).returncode, 42)
        if real_gh := os.environ.get('MICROVM_TEST_GH'):
            stock.unlink()
            stock.symlink_to(real_gh)
            output = subprocess.check_output([gh, '--version'], env=env, timeout=5)
            self.assertIn(b'gh version', output)
