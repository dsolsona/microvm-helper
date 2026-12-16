"""Real loopback OpenSSH with throwaway keys, independent of worker logins."""
import contextlib
import os
import fcntl
import http.server
import threading
from pathlib import Path
import shutil
import socket
import subprocess
import tempfile
import time
import unittest
from unittest.mock import patch

from microvm_helper import proxy


def port():
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        return sock.getsockname()[1]


@contextlib.contextmanager
def server(state):
    for key in ('host', 'client'):
        subprocess.run(['ssh-keygen', '-q', '-t', 'ed25519', '-N', '', '-f', state / key], check=True)
    listen = port()
    (state / 'known_hosts').write_text(f'[127.0.0.1]:{listen} ' + (state / 'host.pub').read_text())
    (state / 'ssh_config').write_text(f'''Host root
 HostName 127.0.0.1
 User root
 Port {listen}
 UserKnownHostsFile {state}/known_hosts
 StrictHostKeyChecking yes
 IdentityFile {state}/client
 IdentitiesOnly yes
 BatchMode yes
''')
    (state / 'sshd_config').write_text(f'''ListenAddress 127.0.0.1
Port {listen}
HostKey {state}/host
PidFile {state}/pid
AuthorizedKeysFile {state}/client.pub
StrictModes no
PasswordAuthentication no
KbdInteractiveAuthentication no
PermitRootLogin prohibit-password
AllowUsers root
UsePAM yes
''')
    cmd = ['/usr/sbin/sshd', '-D', '-e', '-f', str(state / 'sshd_config')]
    if os.getuid():
        cmd = ['sudo', '-n', *cmd]
    with subprocess.Popen(cmd, stderr=subprocess.PIPE) as process:
        try:
            for _ in range(100):
                if process.poll() is not None:
                    raise RuntimeError(process.stderr.read())
                if (state / 'pid').exists():
                    break
                time.sleep(.02)
            yield
        finally:
            process.terminate()
            process.wait(timeout=5)


@unittest.skipUnless(os.getenv('MICROVM_TEST_SSHD') == '1' and shutil.which('sshd'),
                     'set MICROVM_TEST_SSHD=1 inside a disposable guest with sshd and sudo')
class SSHTests(unittest.TestCase):
    def test_reverse_forward(self):
        class Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                self.send_response(400)
                self.end_headers()
                self.wfile.write(b'invalid proxy request\n')

            def log_message(self, *args):
                pass

        with tempfile.TemporaryDirectory() as tmp, contextlib.ExitStack() as stack:
            host = stack.enter_context(http.server.ThreadingHTTPServer(('127.0.0.1', 0), Handler))
            threading.Thread(target=host.serve_forever, daemon=True).start()
            stack.callback(host.shutdown)
            targets = {'http': host.server_port}
            workers = []
            for name in ('first', 'second'):
                state = Path(tmp) / name
                state.mkdir()
                stack.enter_context(server(state))
                pinned = (state / 'known_hosts').read_text()
                guest = port()
                stack.enter_context(patch.dict(proxy.PORTS, http=guest))
                tunnel = proxy.Tunnel(state)
                stack.callback(tunnel.stop)
                with socket.socket() as conflict:
                    conflict.bind(('127.0.0.1', guest))
                    conflict.listen()
                    with self.assertRaisesRegex(ValueError, 'reverse forward'):
                        tunnel.ensure(targets)
                    self.assertEqual(conflict.getsockname()[1], guest)
                with (state / 'lock').open('w') as lock:
                    os.set_inheritable(lock.fileno(), True)
                    fcntl.flock(lock, fcntl.LOCK_EX)
                    tunnel.ensure(targets)
                with (state / 'lock').open() as lock:
                    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                first = tunnel.process
                tunnel.ensure(targets)
                self.assertIs(first, tunnel.process)
                first.kill()
                first.wait(timeout=3)
                tunnel.ensure(targets)
                self.assertIsNot(first, tunnel.process)
                orphan = tunnel.process
                tunnel.path.unlink()
                # Provisioning must never fall back to a different connection.
                self.assertNotEqual(tunnel.command('root', 'true').returncode, 0)
                tunnel.ensure(targets)
                self.assertIsNotNone(orphan.poll())
                workers.append((tunnel, guest))
            # A cached connection must not outlive a change in guest trust.
            (state / 'known_hosts').write_text('')
            with self.assertRaisesRegex(ValueError, 'reverse forward'):
                tunnel.ensure(targets)
            self.assertFalse(tunnel.path.exists())
            (state / 'known_hosts').write_text(pinned)
            tunnel.ensure(targets)
            workers[0][0].stop()
            self.assertIsNotNone(workers[1][0].inspect(targets))
            workers[1][0].stop()
            for tunnel, guest in workers:
                self.assertFalse(tunnel.path.exists())
                self.assertIsNotNone(tunnel.process.poll())
            with patch.object(tunnel, 'inspect', side_effect=KeyboardInterrupt):
                with self.assertRaises(KeyboardInterrupt):
                    tunnel.ensure(targets)
            self.assertIsNotNone(tunnel.process.poll())
            self.assertFalse(tunnel.path.exists())
