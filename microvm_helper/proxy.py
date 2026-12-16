"""Host side of the optional worker reverse forwards. Called under the worker lock."""
import base64
import hashlib
import http.client
import json
import os
from pathlib import Path
import re
import select
import shlex
import signal
import socket
import ssl
import stat
import struct
import subprocess
import sys
import tempfile
import time

PORTS = {'http': 3128, 'github': 3134}
SSH = '/usr/bin/ssh'
CONTROL = 'proxy.sock'
GUEST = Path(__file__).with_name('proxy_guest.py')


def require(ok, message):
    if not ok:
        raise ValueError(message)


def trusted(path):
    require(path.is_absolute() and path.resolve(strict=True) == path, 'expected a canonical host path')
    for parent in path.parents:
        info = parent.stat()
        require(info.st_uid in (0, os.getuid()) and
                (not info.st_mode & 0o022 or info.st_mode & stat.S_ISVTX and info.st_uid == 0),
                'unsafe host directory')


def asset(path):
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), 'rb') as file:
        info = os.fstat(file.fileno())
        mask = 0o022 if path.suffix == '.pem' else 0o077
        require(stat.S_ISREG(info.st_mode) and info.st_uid == os.getuid() and
                info.st_nlink == 1 and not info.st_mode & mask and 0 < info.st_size <= 65536,
                f'unsafe client file {path.name}')
        return file.read(65536)


def client(modes):
    root = Path(os.environ.get('XDG_CONFIG_HOME') or Path.home() / '.config')
    directory = root / 'agent-proxy/client'
    trusted(directory)
    info = directory.stat()
    require(stat.S_ISDIR(info.st_mode) and info.st_uid == os.getuid() and not info.st_mode & 0o077,
            'expected a private agent-proxy/client directory')
    binary = Path(os.environ.get('MICROVM_AP') or Path.home() / '.local/bin/ap')
    trusted(binary)
    info = binary.stat()
    require(stat.S_ISREG(info.st_mode) and info.st_uid in (0, os.getuid()) and
            not info.st_mode & 0o022 and os.access(binary, os.X_OK), 'unsafe ap executable')
    targets = {}
    for mode in modes:
        raw = asset(directory / (mode + '.addr'))
        match = re.fullmatch(rb'127\.0\.0\.1:([1-9][0-9]{0,4})', raw)
        require(match and int(match[1]) <= 65535, f'invalid {mode}.addr, expected 127.0.0.1:PORT')
        targets[mode] = int(match[1])
    require(len(set(targets.values())) == len(targets), 'duplicate gateway ports')
    files = {}
    if 'github' in modes:
        password = asset(directory / 'github.password').strip()
        pem = asset(directory / 'github.pem')
        require(re.fullmatch(rb'[a-fA-F0-9]{64}', password), 'invalid GitHub client password')
        require(re.fullmatch(rb'-----BEGIN CERTIFICATE-----[a-zA-Z0-9+/=\r\n]+-----END CERTIFICATE-----\s*', pem),
                'expected a single public GitHub certificate')
        files = {'github.addr': f"127.0.0.1:{PORTS['github']}", 'github.pem': pem.decode(),
                 'github.password': password.decode()}
    return binary, targets, files


def daemon_owns(binary, connection):
    # Match the *accepted* TCP socket before sending any CONNECT password.
    local, remote = (f'0100007F:{addr[1]:04X}' for addr in
                     (connection.getpeername(), connection.getsockname()))
    for _ in range(10):
        for row in Path('/proc/net/tcp').read_text().splitlines()[1:]:
            fields = row.split()
            if fields[1:4] != [local, remote, '01'] or fields[7] != str(os.getuid()):
                continue
            for proc in Path('/proc').glob('[0-9]*'):
                try:
                    if not (proc / 'exe').samefile(binary):
                        continue
                    if (proc / 'cmdline').read_bytes().split(b'\0')[1:2] != [b'_daemon']:
                        continue
                    for fd in (proc / 'fd').iterdir():
                        if os.readlink(fd) == f'socket:[{fields[9]}]':
                            return True
                except OSError:
                    continue
        time.sleep(.02)
    return False


def gateway(binary, targets, files):
    for mode, port in targets.items():
        try:
            with socket.create_connection(('127.0.0.1', port), timeout=3) as sock:
                require(daemon_owns(binary, sock), f'{mode} listener is not the managed ap daemon')
                if mode == 'http':
                    sock.sendall(b'GET / HTTP/1.1\r\nHost: localhost\r\n\r\n')
                    response = http.client.HTTPResponse(sock)
                    response.begin()
                    require(response.status == 400 and response.read(64) == b'invalid proxy request\n',
                            'unexpected HTTP gateway response')
                else:
                    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
                    ctx.verify_flags |= ssl.VERIFY_X509_PARTIAL_CHAIN
                    ctx.load_verify_locations(cadata=files['github.pem'])
                    sock.sendall(b'GET / HTTP/1.1\r\nHost: localhost\r\n\r\n')
                    challenge = http.client.HTTPResponse(sock)
                    challenge.begin()
                    require(challenge.status == 407 and
                            challenge.getheader('Proxy-Authenticate') == 'Basic realm="agent-proxy"' and
                            not challenge.read(1), 'unexpected GitHub gateway response')
                    auth = base64.b64encode(('ap:' + files['github.password']).encode())
                    sock.sendall(b'CONNECT github.com:443 HTTP/1.1\r\nHost: github.com:443\r\n'
                                 b'Proxy-Authorization: Basic ' + auth + b'\r\n\r\n')
                    response = http.client.HTTPResponse(sock)
                    response.begin()
                    require(response.status == 200, 'GitHub gateway rejected client')
                    # TLS terminates locally. Never send an upstream request.
                    with ctx.wrap_socket(sock, server_hostname='github.com'):
                        pass
        except (OSError, http.client.HTTPException):
            raise ValueError(f'{mode} gateway unavailable or client trust mismatch') from None


class Tunnel:
    def __init__(self, state):
        self.state = state
        self.path = state / CONTROL
        self.pidfile = state / 'proxy.pid'
        self.env = {'PATH': '/usr/bin:/bin', 'LC_ALL': 'C'}
        self.ssh = [SSH, '-F', 'ssh_config', '-S', CONTROL, '-o', 'IdentityAgent=none',
                    '-o', 'ForwardAgent=no', '-o', 'ConnectTimeout=5']

    def command(self, *args, data=b'', timeout=10):
        # A missing mux socket normally makes ssh open a second connection.
        # Only the checked master may carry probes or provisioning stdin.
        return subprocess.run([*self.ssh, '-o', 'ProxyCommand=/usr/bin/false', *args],
                              cwd=self.state, env=self.env, input=data, timeout=timeout,
                              stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)

    def owned(self, pid):
        proc = Path('/proc') / str(pid)
        argv = (proc / 'cmdline').read_bytes().split(b'\0')
        if (argv[:len(self.ssh) + 1] == list(map(os.fsencode, [*self.ssh, '-MN'])) and
                (proc / 'exe').samefile(SSH) and (proc / 'cwd').samefile(self.state)):
            return argv
        return None

    def orphan(self):
        # Losing the control pathname does not release sshd's reverse forwards.
        # Pin the process before checking its identity to avoid PID reuse races.
        if self.pidfile.is_symlink():
            raise ValueError('unsafe proxy PID file')
        if not self.pidfile.exists():
            return
        require(self.pidfile.is_file(), 'unsafe proxy PID file')
        record = self.pidfile.read_text().split()
        require(record and record[0].isdecimal(), 'invalid proxy PID file')
        pid = int(record[0])
        try:
            fd = os.pidfd_open(pid)
            try:
                if self.owned(pid):
                    signal.pidfd_send_signal(fd, signal.SIGTERM)
                    require(select.select([fd], [], [], 5)[0], 'orphaned proxy SSH did not exit')
                    if hasattr(self, 'process'):
                        self.process.wait(timeout=5)
            finally:
                os.close(fd)
        except (ProcessLookupError, FileNotFoundError):
            pass
        self.pidfile.unlink()

    def identity(self):
        # OpenSSH does not re-read known_hosts when multiplexing a session.
        digest = hashlib.sha256()
        for name in ('ssh_config', 'known_hosts'):
            path = self.state / name
            require(not path.is_symlink() and path.is_file(), f'unsafe worker {name}')
            digest.update(hashlib.sha256(path.read_bytes()).digest())
        return digest.hexdigest()

    def matches(self, targets):
        master = self.master()
        if not master or master[1] != [*map(os.fsencode, self.arguments(targets)), b'']:
            return False
        require(not self.pidfile.is_symlink(), 'unsafe proxy PID file')
        return self.pidfile.is_file() and self.pidfile.read_text().split() == [
            str(master[0]), self.identity()]

    def master(self, cleanup=False):
        try:
            info = self.path.lstat()
        except FileNotFoundError:
            return None
        require(stat.S_ISSOCK(info.st_mode) and info.st_uid == os.getuid(), 'unsafe proxy socket')
        with socket.socket(socket.AF_UNIX) as sock:
            sock.settimeout(2)
            try:
                # Keep the Unix socket name short even under deep state paths.
                directory = os.open(self.state, os.O_DIRECTORY)
                try:
                    sock.connect(f'/proc/self/fd/{directory}/{CONTROL}')
                finally:
                    os.close(directory)
            except ConnectionRefusedError:
                if cleanup:
                    self.path.unlink()
                return None
            pid, uid, _ = struct.unpack('3i', sock.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
            argv = self.owned(pid)
            require(uid == os.getuid() and argv, 'unrecognized proxy socket owner')
        return pid, argv

    def stop(self):
        if not self.master(cleanup=True):
            self.orphan()
            return
        if self.command('-O', 'exit', 'root').returncode:
            raise ValueError('cannot stop proxy SSH')
        if hasattr(self, 'process'):
            self.process.wait(timeout=5)
        for _ in range(50):
            if not self.path.exists():
                self.pidfile.unlink(missing_ok=True)
                return
            time.sleep(.04)
        raise ValueError('proxy SSH did not exit')

    def arguments(self, targets):
        args = [*self.ssh, '-MN', '-o', 'ExitOnForwardFailure=yes',
                '-o', 'ServerAliveInterval=10', '-o', 'ServerAliveCountMax=3']
        for mode, port in targets.items():
            args.extend(['-R', f'127.0.0.1:{PORTS[mode]}:127.0.0.1:{port}'])
        return [*args, 'root']

    def inspect(self, targets):
        if self.command('-O', 'check', 'root').returncode:
            return None
        ports = {mode: PORTS[mode] for mode in targets}
        result = self.command('root', 'python3 -I - check ' + shlex.quote(json.dumps(ports)),
                              data=GUEST.read_bytes())
        if not result.returncode:
            return result.stdout.strip()
        return None

    def ensure(self, targets):
        args = self.arguments(targets)
        if self.matches(targets):
            digest = self.inspect(targets)
            if digest is not None:
                return digest
        self.stop()
        identity = self.identity()
        marker = self.state / 'proxy-starting'
        if not marker.exists():
            marker.touch(exist_ok=False)
        self.process = process = subprocess.Popen(
            args, cwd=self.state, env=self.env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL, close_fds=True, start_new_session=True)
        try:
            with tempfile.NamedTemporaryFile(dir=self.state, delete=False) as pidfile:
                pidfile.write(f'{process.pid} {identity}\n'.encode())
            os.replace(pidfile.name, self.pidfile)
            for _ in range(150):
                if process.poll() is not None:
                    break
                if self.path.exists() and self.matches(targets):
                    digest = self.inspect(targets)
                    if digest is not None:
                        return digest
                    break
                time.sleep(.05)
            raise ValueError('SSH reverse forward failed, check guest ports and SSH connectivity')
        except BaseException:
            process.terminate()
            try:
                process.wait(timeout=3)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
            self.pidfile.unlink(missing_ok=True)
            raise

    def install(self, binary, targets, files, digest):
        payload = b''
        if files:
            payload = binary.read_bytes()
            require(payload[:6] == b'\x7fELF\x02\x01' and payload[18:20] == b'\x3e\0',
                    'ap must be a Linux x86-64 executable')
            if hashlib.sha256(payload).hexdigest().encode() == digest:
                payload = b''
        ports = {mode: PORTS[mode] for mode in targets}
        header = json.dumps(dict(ports=ports, files=files)).encode()
        command = 'python3 -I -c ' + shlex.quote(GUEST.read_text()) + ' install'
        require(self.matches(targets), 'worker SSH identity changed before proxy installation')
        result = self.command('root', command, data=header + b'\n' + payload, timeout=60)
        require(not result.returncode, 'guest proxy installation failed, check stock tools, paths and ap compatibility')


def main(action, state):
    tunnel = Tunnel(state)
    if action == 'stop':
        tunnel.stop()
        return
    proxy = json.loads((state / 'profile.json').read_text()).get('agent_proxy', {})
    modes = [mode for mode in PORTS if proxy.get(mode)]
    if not modes or (state / 'seed').exists():
        require(action == 'status', 'saved worker is not enabled for proxy access')
        return
    label = ','.join(modes)
    if action == 'status':
        try:
            binary, targets, files = client(modes)
            if tunnel.matches(targets):
                gateway(binary, targets, files)
                if tunnel.inspect(targets) is not None:
                    print(f'agent-proxy ({label}) healthy')
                    return
        except (OSError, ValueError, subprocess.SubprocessError):
            pass
        print(f'agent-proxy ({label}) unavailable')
        return
    approval = f'{state.name}:{label}'
    require(os.environ.get('MICROVM_AGENT_PROXY') == approval,
            f'review gateway access and set MICROVM_AGENT_PROXY={approval} for this worker')
    try:
        binary, targets, files = client(modes)
        gateway(binary, targets, files)
        digest = tunnel.ensure(targets)
        tunnel.install(binary, targets, files, digest)
    except BaseException:
        # Do not leave an old route pointing to a failed or replaced listener.
        tunnel.stop()
        raise


if __name__ == '__main__':
    for sig in (signal.SIGTERM, signal.SIGHUP):
        signal.signal(sig, lambda *_: sys.exit(1))
    try:
        main(sys.argv[1], Path(sys.argv[2]))
    except subprocess.TimeoutExpired:
        sys.exit('microvm: agent-proxy: timed out checking the worker SSH connection')
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        sys.exit(f'microvm: agent-proxy: {error}')
