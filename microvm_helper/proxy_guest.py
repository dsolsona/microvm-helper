"""Streamed to the worker over the verified root SSH connection."""
import hashlib
import http.client
import json
import os
from pathlib import Path
import pwd
import stat
import subprocess
import sys
import tempfile

ROOT = Path('/usr/local/lib/microvm-proxy')
CLIENT = Path('/run/microvm-proxy')
ENV = Path('/etc/profile.d/microvm-proxy.sh')
BIN = Path('/usr/local/bin')


def listeners(ports):
    # A mux session runs under the same sshd process as its reverse forwards.
    # A fallback connection, unrelated listener or wildcard bind must fail.
    sockets = {}
    for line in Path('/proc/net/tcp').read_text().splitlines()[1:]:
        fields = line.split()
        address, port = fields[1].split(':')
        port = int(port, 16)
        if fields[3] == '0A' and port in ports.values():
            if address != '0100007F' or port in sockets:
                sys.exit(1)
            sockets[port] = fields[9]
    if len(sockets) != len(ports):
        sys.exit(1)
    pid = os.getppid()
    while pid > 1:
        proc = Path('/proc') / str(pid)
        if (proc / 'comm').read_text().strip() in ('sshd', 'sshd-session'):
            owned = {os.readlink(fd) for fd in (proc / 'fd').iterdir()}
            if all('socket:[' + inode + ']' in owned for inode in sockets.values()):
                return sockets
            break
        pid = int((proc / 'stat').read_text().rsplit(')', 1)[1].split()[1])
    sys.exit(1)


def probe(ports):
    for mode, port in ports.items():
        conn = http.client.HTTPConnection('127.0.0.1', port, timeout=3)
        try:
            conn.request('GET', '/')
            response = conn.getresponse()
            if mode == 'http':
                if response.status != 400 or response.read(64) != b'invalid proxy request\n':
                    sys.exit(1)
            elif response.status != 407 or response.getheader('Proxy-Authenticate') != 'Basic realm="agent-proxy"':
                sys.exit(1)
        finally:
            conn.close()


def directory(path, uid=0, mode=0o755):
    if path.resolve() != path:
        sys.exit(1)
    if not path.exists():
        path.mkdir(mode=mode)
        path.chmod(mode)
        os.chown(path, uid, -1, follow_symlinks=False)
    info = path.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != uid or info.st_mode & 0o022:
        sys.exit(1)


def write(path, data, mode, uid=0, managed=False):
    # Never truncate existing files, follow destination links or replace foreign tools.
    if path.is_symlink() or path.parent.resolve() != path.parent:
        sys.exit(1)
    if path.exists():
        info = path.lstat()
        if not stat.S_ISREG(info.st_mode) or info.st_uid != uid or info.st_nlink != 1:
            sys.exit(1)
        if managed:
            if path.read_bytes() != data:
                sys.exit(1)
            if stat.S_IMODE(info.st_mode) == mode:
                return
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as out:
        try:
            out.write(data)
            out.flush()
            os.fchmod(out.fileno(), mode)
            os.fchown(out.fileno(), uid, -1)
            os.replace(out.name, path)
        finally:
            Path(out.name).unlink(missing_ok=True)


def wrapper(tool):
    # ap uses LookPath and exec. Keep stock git first for gh and Git subprocesses.
    return f'''#!/bin/sh
# A lost tunnel must not send the local password to a replacement listener.
/usr/bin/awk 'NR == FNR {{address=$1; inode=$2; next}} $4 == "0A" && $2 == address && $10 == inode {{ok=1}}
END {{exit !ok}}' {ROOT}/listener /proc/net/tcp || {{
    echo "GitHub forward unavailable, reconnect the worker" >&2
    exit 1
}}
test -x /usr/bin/{tool} || {{ echo "Missing stock {tool}" >&2; exit 1; }}
unset AP_PROXY AP_CA AP_CONFIG AP_CLOUD_PASSWORD
export AP_CLIENT_DIR={CLIENT} PATH=/usr/bin:/bin:$PATH
exec {ROOT}/ap {tool} "$@"
'''.encode()


def install(ports, files, binary):
    sockets = listeners(ports)
    if 'http' in ports:
        write(ENV, b"""export HTTP_PROXY=http://127.0.0.1:3128 HTTPS_PROXY=http://127.0.0.1:3128
export http_proxy="$HTTP_PROXY" https_proxy="$HTTPS_PROXY"
export NO_PROXY=localhost,127.0.0.1,::1 no_proxy=localhost,127.0.0.1,::1
""", 0o644, managed=True)
    if files:
        user = pwd.getpwnam('dev')
        directory(ROOT)
        directory(CLIENT, user.pw_uid, 0o700)
        port = ports['github']
        write(ROOT / 'listener', f'0100007F:{port:04X} {sockets[port]}\n'.encode(), 0o644)
        if binary:
            write(ROOT / 'ap', binary, 0o755)
        for name in ('github.addr', 'github.pem', 'github.password'):
            write(CLIENT / name, files[name].encode(), 0o600, user.pw_uid)
        for tool in ('git', 'gh'):
            subprocess.run([ROOT / 'ap', tool, '--version'], user=user.pw_uid,
                           group=user.pw_gid, extra_groups=[], check=True,
                           env=dict(HOME=user.pw_dir, PATH='/usr/bin:/bin', AP_CLIENT_DIR=str(CLIENT)),
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            write(BIN / tool, wrapper(tool), 0o755, managed=True)


if __name__ == '__main__':
    if sys.argv[1] == 'check':
        ports = json.loads(sys.argv[2])
        listeners(ports)
        probe(ports)
        binary = ROOT / 'ap'
        if 'github' in ports and binary.resolve() == binary and binary.is_file():
            print(hashlib.sha256(binary.read_bytes()).hexdigest())
    else:
        data = json.loads(sys.stdin.buffer.readline())
        install(data['ports'], data['files'], sys.stdin.buffer.read())
