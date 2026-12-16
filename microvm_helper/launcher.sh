#!/usr/bin/env bash
# Extracted and modified from Almanac; see NOTICE. Containers stay inside the guest.
set -euo pipefail

python=${MICROVM_PYTHON:-python3}

lib=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)
base=${MICROVM_STATE_DIR:-${XDG_STATE_HOME:-$HOME/.local/state}/microvm}
state=$base
name=
image_pool=
repo=$PWD
base_key=
docker=0 codex=0 tern=0 github_auth=0 codex_auth=0 proxy_http=0 proxy_github=0
default_cpus=2 default_memory_mib=4096 default_disk_gib=20
if [[ -n ${MICROVM_PROFILE:-} ]]; then
    settings=$("$python" "$lib/config.py" shell) || exit 1
    eval "$settings"
fi
jail=
guest= gateway= subnet= tap= chain= guest_mac=
prompt=

fail() { printf 'microvm: %s\n' "$*" >&2; exit 1; }

usage() {
    "$python" "$lib/help.py"
}

number() {
    local name=$1 value=$2 minimum=$3 maximum=$4
    [[ $value =~ ^[1-9][0-9]{0,5}$ ]] || fail "$name must be a decimal integer"
    (( value >= minimum && value <= maximum )) || fail "$name must be $minimum..$maximum"
}

select_instance() {
    name=$1
    [[ $name =~ ^[a-z][a-z0-9-]{0,31}$ ]] || fail 'NAME must be 1..32 lowercase letters, digits or hyphens, starting with a letter'
    state=$base/instances/$name
    [[ $state == "$(realpath -m -- "$state")" ]] || fail 'instance directory must not contain symlinks'
    jail=$state/jailer/firecracker/$name/root
    # Partial instances have no address until allocation completes.
    guest=-; gateway=; subnet=; tap=; chain=; guest_mac=
    if [[ -f $state/network-slot ]]; then
        local slot
        read -r slot < "$state/network-slot"
        use_slot "$slot"
    fi
}

reserve_random_instance() {
    local -a adjectives=(
        brave bright calm clever cosmic cozy curious dapper eager fancy fizzy fluffy
        friendly fuzzy gentle happy jolly lazy lively lucky mellow merry nimble
        playful quiet rapid sad silly sleepy sunny swift zesty
    ) animals=(
        alpaca badger bat bear beaver bison bobcat camel
        capybara cat cheetah cobra coyote crane deer dingo
        dolphin donkey eagle falcon ferret finch fox frog
        gecko giraffe goat goose hamster hare hedgehog heron
        hippo ibis iguana jaguar koala lemur leopard lion
        llama lynx marmot meerkat moose moth newt octopus
        otter owl panda parrot penguin puma quail rabbit
        raven seal sloth squirrel tiger turtle walrus zebra
    )
    [[ $base/instances == "$(realpath -m -- "$base/instances")" ]] \
        || fail 'instance directory must not contain symlinks'
    mkdir -p -- "$base/instances"
    local attempt candidate
    for ((attempt=0; attempt<128; attempt++)); do
        candidate=${adjectives[RANDOM % ${#adjectives[@]}]}-${animals[RANDOM % ${#animals[@]}]}
        # Atomic mkdir reserves the name across concurrent launchers.
        if mkdir -m 700 -- "$base/instances/$candidate" 2>/dev/null; then
            select_instance "$candidate"
            return
        fi
        [[ -e $base/instances/$candidate || -L $base/instances/$candidate ]] \
            || fail 'cannot create instance directory'
    done
    fail 'could not reserve a random VM name; supply NAME explicitly'
}

use_slot() {
    local slot=$1
    number network-slot "$slot" 1 1023
    local prefix=192.168.$((224 + slot / 64)) offset=$((slot % 64 * 4))
    gateway=$prefix.$((offset + 1))
    guest=$prefix.$((offset + 2))
    subnet=$prefix.$offset/30
    tap=mvfc$slot
    chain=MVFC_$slot
    printf -v guest_mac '06:%02x:c0:a8:f0:%02x' "$((slot / 256))" "$((slot % 256))"
}

reserve_network() {
    (
        exec 8> "$base/network.lock"
        flock 8
        [[ ! -f $state/network-slot ]] || exit 0
        local path slot
        local -A used=()
        for path in "$base"/instances/*/network-slot; do
            [[ -f $path ]] || continue
            read -r slot < "$path"
            number network-slot "$slot" 1 1023
            used[$slot]=1
        done
        for ((slot=1; slot<=1023; slot++)); do
            if [[ -z ${used[$slot]:-} ]]; then
                printf '%s\n' "$slot" > "$state/network-slot"
                exit 0
            fi
        done
        fail 'all 1023 network slots are reserved; delete unused guests to release slots'
    )
    local slot
    read -r slot < "$state/network-slot"
    use_slot "$slot"
}

download() {
    (
    local url=$1 digest=$2 destination=$3
    exec 8> "$destination.lock"
    flock 8
    if [[ ! -e $destination ]]; then
        curl --fail --location --show-error --proto '=https' --tlsv1.2 \
            --connect-timeout 15 --max-time 600 --output "$destination.part" "$url"
        printf '%s  %s\n' "$digest" "$destination.part" | sha256sum --check --status \
            || fail "checksum mismatch: $destination.part (not installed)"
        mv -- "$destination.part" "$destination"
    fi
    printf '%s  %s\n' "$digest" "$destination" | sha256sum --check --status \
        || fail "checksum mismatch: $destination (remove this cached file to download again)"
    )
}

running() {
    [[ -f $jail/firecracker.pid ]] || return 1
    local pid='' executable='' expected=''
    # Jailer creates the PID file as root before dropping privileges.
    if [[ -r $jail/firecracker.pid ]]; then
        pid=$(cat -- "$jail/firecracker.pid") || fail "cannot read PID file: $jail/firecracker.pid; VM preserved"
    else
        pid=$(sudo cat -- "$jail/firecracker.pid") || fail "cannot read PID file: $jail/firecracker.pid; VM preserved"
    fi
    [[ $pid =~ ^[1-9][0-9]*$ ]] || fail "invalid PID in $jail/firecracker.pid; VM preserved"
    [[ -d /proc/$pid ]] || return 1
    if ! executable=$(stat -L -c '%d:%i' "/proc/$pid/exe" 2>/dev/null); then
        [[ ! -d /proc/$pid ]] && return 1
        fail "cannot inspect process $pid; VM preserved"
    fi
    expected=$(stat -L -c '%d:%i' "$jail/firecracker") || fail 'cannot identify jailed executable; VM preserved'
    # A jailed process may report /firecracker; compare identity rather than its path.
    [[ $executable == "$expected" ]]
}

prerequisite() {
    local label=$1 detail
    shift
    if detail=$("$@" 2>&1); then
        printf '  ✓ %s\n' "$label"
    else
        printf '  ✗ %s\n' "$label" >&2
        [[ -z $detail ]] || printf '    %s\n' "$detail" >&2
        prerequisite_failures=$((prerequisite_failures + 1))
    fi
}

check_cgroup() { [[ $(stat -fc %T /sys/fs/cgroup) == cgroup2fs ]]; }
check_forwarding() { [[ $(cat /proc/sys/net/ipv4/ip_forward) == 1 ]]; }

check_kvm() {
    "$python" - <<'PY'
import fcntl, os
fd = os.open('/dev/kvm', os.O_RDWR | os.O_CLOEXEC)
assert fcntl.ioctl(fd, 0xAE00, 0) == 12, 'unsupported KVM API'
vm = fcntl.ioctl(fd, 0xAE01, 0)
os.close(vm)
os.close(fd)
PY
}

check() {
    local prerequisite_failures=0 tool
    printf 'Host prerequisites\n'
    prerequisite 'x86_64 Linux' test "$(uname -s)-$(uname -m)" = Linux-x86_64
    prerequisite 'Running as a normal user (not root)' test "$EUID" -ne 0
    printf '\nRequired commands\n'
    for tool in bash curl sha256sum tar unsquashfs mkfs.ext4 ssh ssh-keygen scp git cp \
        ip iptables ip6tables sudo "$python" flock realpath truncate install sed stat readlink mount umount find; do
        if [[ $tool == "$python" ]]; then
            prerequisite 'Python runtime' command -v "$tool"
        else
            prerequisite "$tool" command -v "$tool"
        fi
    done
    printf '\nVirtualization and networking\n'
    prerequisite '/dev/kvm is readable and writable' test -r /dev/kvm -a -w /dev/kvm
    prerequisite '/dev/net/tun is available' test -e /dev/net/tun
    prerequisite 'cgroup v2' check_cgroup
    prerequisite 'IPv4 forwarding is enabled' check_forwarding
    if command -v "$python" >/dev/null && test -r /dev/kvm -a -w /dev/kvm; then
        prerequisite 'KVM API supports VM creation' check_kvm
    else
        printf '  – KVM API probe waits for an accessible device and Python\n'
    fi
    printf '\nReflink-capable state storage is required; checked when cloning a disk.\n'
    (( prerequisite_failures == 0 )) || fail "$prerequisite_failures host prerequisites failed; run microvm check for details"
    printf 'Host prerequisites passed. Network/image preparation will require sudo.\n'
}

ssh_guest() { ssh -F "$state/ssh_config" "$@"; }

check_local_tern() { "$python" "$lib/tern.py" check; }
check_tern_runtime() { "$python" "$lib/tern.py" check-runtime; }

restore_tern_agent() { ssh_guest dev 'python3 /usr/local/lib/microvm-tern/session.py restore'; }

check_legacy_agent() {
    local status=0
    ssh_guest dev 'tmux has-session -t codex 2>/dev/null' || status=$?
    [[ $status == 1 ]] || fail 'existing tmux Codex session or unknown session state; use microvm codex to attach'
}

install_tern_runtime() {
    local digest remote_digest session_status=0
    digest=$(sha256sum -- "$(command -v tern)"); digest=${digest%% *}
    remote_digest=$(ssh_guest root 'if test -f /usr/local/lib/microvm-tern/tern; then sha256sum /usr/local/lib/microvm-tern/tern; fi')
    if [[ ${remote_digest%% *} != "$digest" ]]; then
        ssh_guest dev 'if test -f /usr/local/lib/microvm-tern/session.py; then python3 /usr/local/lib/microvm-tern/session.py status; else exit 1; fi' || session_status=$?
        [[ $session_status == 1 ]] || fail 'Tern runtime differs or cannot be inspected; close its tasks before updating this worker'
        ssh_guest root 'if test -f /etc/systemd/system/microvm-tern-session.service; then
systemctl stop microvm-tern-remote.service microvm-tern-session.service
fi'
        scp -F "$state/ssh_config" "$(command -v tern)" root:/tmp/microvm-tern-runtime
        ssh_guest root 'set -e
install -d -m 755 /usr/local/lib/microvm-tern
install -m 755 /tmp/microvm-tern-runtime /usr/local/lib/microvm-tern/tern.new
mv /usr/local/lib/microvm-tern/tern.new /usr/local/lib/microvm-tern/tern
rm /tmp/microvm-tern-runtime'
    fi
    scp -F "$state/ssh_config" "$lib/tern_guest.py" root:/tmp/microvm-tern-session.py
    ssh_guest root 'set -e
install -m 644 /tmp/microvm-tern-session.py /usr/local/lib/microvm-tern/session.py
rm /tmp/microvm-tern-session.py
/usr/local/lib/microvm-tern/tern --version'
}

prepare_tern() {
    local fingerprint
    install_tern_runtime
    ssh_guest root bash -s <<GUEST
set -euo pipefail
install -d -m 700 -o dev -g dev /home/dev/.local/state/microvm-tern
for service in session remote; do
    cat > /etc/systemd/system/microvm-tern-\$service.service <<UNIT
[Unit]
Wants=network-online.target
After=network-online.target
[Service]
User=dev
WorkingDirectory=/home/dev/workspace/.worktrees/codex
UMask=0077
Environment=TERN_CONFIG_DIR=/home/dev/.local/state/microvm-tern/config
Environment=TERN_DAEMON_SOCKET=/home/dev/.local/state/microvm-tern/session.sock
Environment=STENCIL_LOG_DIR=/home/dev/.local/state/microvm-tern/logs
UNIT
done
cat >> /etc/systemd/system/microvm-tern-session.service <<'UNIT'
ExecStart=/usr/local/lib/microvm-tern/tern daemon --socket /home/dev/.local/state/microvm-tern/session.sock
[Install]
WantedBy=multi-user.target
UNIT
cat >> /etc/systemd/system/microvm-tern-remote.service <<'UNIT'
ExecStart=/usr/local/lib/microvm-tern/tern remote serve --user --listen $guest:8376 --state-dir /home/dev/.local/state/microvm-tern/remote --authorized-keys /home/dev/.local/state/microvm-tern/authorized_keys --relay none
[Install]
WantedBy=multi-user.target
UNIT
GUEST
    "$python" "$lib/tern.py" keys | ssh_guest dev 'umask 077
cat > /home/dev/.local/state/microvm-tern/authorized_keys.new
mv /home/dev/.local/state/microvm-tern/authorized_keys.new /home/dev/.local/state/microvm-tern/authorized_keys'
    ssh_guest root 'systemctl daemon-reload
systemctl enable --now microvm-tern-session.service microvm-tern-remote.service
for attempt in $(seq 1 100); do
    if test -S /home/dev/.local/state/microvm-tern/session.sock; then exit 0; fi
    systemctl is-active --quiet microvm-tern-session.service || exit 1
    sleep .1
done
exit 1'
    fingerprint=$(ssh_guest dev '/usr/local/lib/microvm-tern/tern remote host-key --state-dir /home/dev/.local/state/microvm-tern/remote' |
        "$python" -c 'import json,sys; print(json.load(sys.stdin)["fingerprint"])')
    if [[ -f $state/tern-fingerprint ]]; then
        [[ $(cat "$state/tern-fingerprint") == "$fingerprint" ]] || fail 'Tern host identity changed; worker and previous trust preserved'
    fi
    printf '%s\n' "$fingerprint" > "$state/tern-fingerprint"
    printf 'dev@%s\n' "$guest" > "$state/tern-address"
    ssh_guest dev 'touch /home/dev/.codex/microvm-terminal-tern'
}

connect_tern() {
    "$python" "$lib/tern.py" connect \
        "$(cat "$state/tern-address")" "$(cat "$state/tern-fingerprint")" \
        || fail "local Tern connection failed; VM and Codex preserved. Reconnect: microvm codex $name"
    printf '%s: Codex connected in local Tern.\n' "$name"
}

network_up() {
    # Never reuse an existing interface or replace an operator's firewall policy.
    ! ip link show "$tap" >/dev/null 2>&1 || fail "$tap already exists; stop its VM first"
    "$python" - "$subnet" <<'PY'
import ipaddress, json, subprocess, sys
network = ipaddress.ip_network(sys.argv[1])
routes = json.loads(subprocess.check_output(['ip', '-j', '-4', 'route', 'show', 'table', 'all']))
for route in routes:
    dst = route.get('dst', 'default')
    if dst != 'default' and network.overlaps(ipaddress.ip_network(dst, strict=False)):
        sys.exit(f'Guest subnet {network} overlaps host route {dst}; no network changes made')
PY
    sudo ip tuntap add dev "$tap" mode tap user "$(id -u)"
    sudo ip link set dev "$tap" alias "microvm-firecracker:$state"
    # Guest administrators can send raw frames despite the guest's IPv6 boot flag.
    sudo ip6tables -w -I INPUT 1 -i "$tap" -j DROP
    sudo ip6tables -w -I FORWARD 1 -i "$tap" -j DROP
    sudo ip addr add "$gateway/30" dev "$tap"
    sudo ip link set dev "$tap" up
    sudo iptables -w -N "$chain"
    # Reject common private/special IPv4 destinations before accepting internet traffic.
    local range
    for range in 0.0.0.0/8 10.0.0.0/8 100.64.0.0/10 127.0.0.0/8 \
        169.254.0.0/16 172.16.0.0/12 192.168.0.0/16 224.0.0.0/4 240.0.0.0/4; do
        sudo iptables -w -A "$chain" -d "$range" -j REJECT
    done
    sudo iptables -w -A "$chain" -s "$guest/32" -j ACCEPT
    sudo iptables -w -A "$chain" -j DROP
    sudo iptables -w -I FORWARD 1 -i "$tap" -j "$chain"
    sudo iptables -w -I FORWARD 1 -o "$tap" -d "$guest/32" -m conntrack --ctstate ESTABLISHED,RELATED -j ACCEPT
    # Insert rejection first so concurrent workers cannot put it above our acceptance rule.
    sudo iptables -w -I INPUT 1 -i "$tap" -j REJECT
    sudo iptables -w -I INPUT 1 -i "$tap" -s "$guest/32" -m conntrack --ctstate ESTABLISHED,RELATED -j ACCEPT
    sudo iptables -w -t nat -A POSTROUTING -s "$guest/32" ! -o "$tap" -j MASQUERADE
}

network_down() {
    local alias
    [[ -e /sys/class/net/$tap/ifalias ]] || return 0
    read -r alias < "/sys/class/net/$tap/ifalias" || true
    [[ $alias == "microvm-firecracker:$state" ]] || fail "refusing to remove another workspace's $tap"
    sudo -v
    # A failed start can leave only some of these exact, owned rules installed.
    remove_rule iptables filter FORWARD -i "$tap" -j "$chain"
    remove_rule iptables filter FORWARD -o "$tap" -d "$guest/32" -m conntrack --ctstate ESTABLISHED,RELATED -j ACCEPT
    remove_rule iptables filter INPUT -i "$tap" -s "$guest/32" -m conntrack --ctstate ESTABLISHED,RELATED -j ACCEPT
    remove_rule iptables filter INPUT -i "$tap" -j REJECT
    remove_rule iptables nat POSTROUTING -s "$guest/32" ! -o "$tap" -j MASQUERADE
    if sudo iptables -w -S "$chain" >/dev/null 2>&1; then
        sudo iptables -w -F "$chain"
        sudo iptables -w -X "$chain"
    fi
    remove_rule ip6tables filter INPUT -i "$tap" -j DROP
    remove_rule ip6tables filter FORWARD -i "$tap" -j DROP
    sudo ip link del "$tap"
}

remove_rule() {
    local firewall=$1 table=$2
    shift 2
    if sudo "$firewall" -w -t "$table" -C "$@" 2>/dev/null; then
        sudo "$firewall" -w -t "$table" -D "$@"
    fi
}

proxy_ready=0
proxy_pending=0

proxy_command() {
    "$python" -I "$lib/proxy.py" "$1" "$state" 9>&-
}

proxy_success() {
    if (( proxy_pending )); then rm -f -- "$state/proxy-starting"; fi
    proxy_pending=0
}

connect_proxy() {
    if (( (proxy_http || proxy_github) && !proxy_ready )) && [[ ! -f $state/seed ]]; then
        proxy_pending=1
        proxy_command connect
        proxy_ready=1
    fi
}

start() {
    [[ -f $jail/vm.json ]] || fail 'run setup first'
    if ! running; then
        proxy_ready=0
        sudo -v
        network_down
        # Jailer recreates its device nodes on every launch and rejects existing ones.
        rm -f -- "$jail/api.socket" "$jail/firecracker.pid" \
            "$jail/dev/net/tun" "$jail/dev/kvm" "$jail/dev/urandom" "$jail/dev/userfaultfd"
        network_up
        sudo "$state/bin/jailer" --id "$name" --exec-file "$state/bin/firecracker" \
            --uid "$(id -u)" --gid "$(id -g)" --chroot-base-dir "$state/jailer" \
            --cgroup-version 2 --new-pid-ns --daemonize \
            -- --config-file /vm.json --api-sock /api.socket --log-path /firecracker.log --level Info
        # Let later read-only status/list commands inspect the PID without another sudo login.
        sudo chown -h "$(id -u):$(id -g)" "$jail/firecracker.pid"
        date -u '+%Y-%m-%dT%H:%M:%SZ' > "$state/last-started-at"
    fi
    local attempt
    for (( attempt=0; attempt<60; attempt++ )); do
        if ssh_guest -o ConnectTimeout=1 -o ConnectionAttempts=1 root true 2>/dev/null; then
            printf 'Guest SSH ready.\n'
            return
        fi
        running || fail "VM exited; inspect $jail/firecracker.log"
        sleep 1
    done
    fail "guest SSH did not become ready; VM preserved for inspection at $jail"
}

stop() {
    if [[ -f $state/proxy-worker ]] ||
            { (( proxy_http || proxy_github )) && [[ ! -f $state/seed ]]; }; then
        proxy_command stop
    fi
    if running; then
        # On x86, reboot=k exits the VMM after orderly shutdown; poweroff cannot exit it.
        # Talk directly to PID 1; minimal images need not run D-Bus/logind.
        ssh_guest -o ConnectTimeout=3 root \
            'systemctl --system --no-block --job-mode=replace-irreversibly start reboot.target' \
            || fail 'shutdown request failed; guest preserved'
        local attempt
        for (( attempt=0; attempt<60; attempt++ )); do
            if ! running; then break; fi
            sleep 1
        done
        ! running || fail 'guest is still shutting down; disk and network preserved (no forced kill)'
    fi
    if [[ -d $state ]]; then network_down; fi
    printf 'Guest stopped; disk and credentials preserved.\n'
}

list_instances() (
    local path label
    local -a names=()
    for path in "$base"/instances/*; do
        [[ -d $path ]] || continue
        names+=("${path##*/}")
    done
    for label in "${names[@]}"; do
        select_instance "$label"
        if running; then label=running
        elif [[ -f $state/ready ]]; then label=stopped
        else label=partial; fi
        printf '%s\t%s\t%s\n' "$name" "$label" "$guest"
    done | "$python" "$lib/workers.py" "$base" "${1:-0}"
)

delete_instance() {
    [[ -d $state ]] || { printf '%s: no guest to delete.\n' "$name"; return; }
    # A failed offline edit may have left a loop mount: never traverse it during deletion.
    "$python" - "$state" <<'PY'
from pathlib import Path
import re, sys
state = Path(sys.argv[1])
for line in open('/proc/self/mountinfo'):
    mount = re.sub(r'\\([0-7]{3})', lambda m: chr(int(m[1], 8)), line.split()[4])
    if Path(mount).is_relative_to(state):
        sys.exit(f'Guest state still contains a mounted filesystem: {mount}; unmount before deleting')
PY
    stop
    if [[ -f $state/tern-address ]]; then
        [[ -s $state/tern-fingerprint ]] || fail 'worker Tern identity is missing; disk preserved'
        "$python" "$lib/tern.py" forget "$(cat "$state/tern-address")" "$(cat "$state/tern-fingerprint")" \
            || fail 'could not remove the worker from local Tern; disk preserved for retry'
    fi
    # Keep failed credential removal discoverable under the original name.
    rm -f -- "$state/ready"
    sudo find "$state" -mindepth 1 -maxdepth 1 ! -name lock ! -name network-slot \
        -exec rm -rf -- {} +
    local removed
    removed=$(mktemp -d "$base/deleted-$name.XXXXXX")
    mv -T -- "$state" "$removed"
    sudo rm -rf -- "$removed"
    printf '%s: guest disk and credentials deleted.\n' "$name"
}

prepare_network() {
    local rootfs=$1
    sudo ln -sfn /dev/null "$rootfs/etc/systemd/system/fcnet.service"
    sudo install -d "$rootfs/etc/systemd/network"
    sudo tee "$rootfs/etc/systemd/network/10-microvm.network" >/dev/null <<EOF
[Match]
Name=eth0
[Network]
Address=$guest/30
Gateway=$gateway
LinkLocalAddressing=no
IPv6AcceptRA=no
EOF
    printf 'nameserver 1.1.1.1\nnameserver 8.8.8.8\n' | sudo tee "$rootfs/etc/resolv.conf" >/dev/null
    # networkd runs unprivileged; guest users also need to read DNS configuration.
    sudo chmod 644 "$rootfs/etc/systemd/network/10-microvm.network" "$rootfs/etc/resolv.conf"
    sudo ln -sfn /usr/lib/systemd/system/systemd-networkd.service \
        "$rootfs/etc/systemd/system/multi-user.target.wants/systemd-networkd.service"
}

prepare_image() {
    local assets=$base/downloads build=$state/build rootfs=$state/build/rootfs
    [[ ! -e $jail/rootfs.ext4 && ! -e $state/id_ed25519 && ! -e $build ]] \
        || fail 'partial image/key/build already exists; inspect it before retrying (nothing overwritten)'
    mkdir -p "$assets" "$state/bin"
    download https://github.com/firecracker-microvm/firecracker/releases/download/v1.18.0/firecracker-v1.18.0-x86_64.tgz \
        1ac8eec866dd5eea14efecf6323e22b23eea24054545338a5b34bc5bca6623cd "$assets/firecracker.tgz"
    download https://s3.amazonaws.com/spec.ccfc.min/firecracker-ci/20261105-6ea6634994fa-0/x86_64/vmlinux-6.18.56 \
        af348226aa2a25b846156150d5cdb5dae3bf2a022f1db176e3a2b9a3249817bf "$assets/vmlinux"
    download https://s3.amazonaws.com/spec.ccfc.min/firecracker-ci/20261105-6ea6634994fa-0/x86_64/ubuntu-24.04.squashfs \
        91da33c2013bd1b018f2c1e6b3d37a3316e0ff8c19a71de640d7a4c3ca31b92b "$assets/ubuntu.squashfs"
    mkdir "$build"
    tar -xzf "$assets/firecracker.tgz" -C "$build"
    install -m 700 "$build/release-v1.18.0-x86_64/firecracker-v1.18.0-x86_64" "$state/bin/firecracker"
    install -m 700 "$build/release-v1.18.0-x86_64/jailer-v1.18.0-x86_64" "$state/bin/jailer"
    ssh-keygen -q -t ed25519 -N '' -f "$state/id_ed25519"
    sudo unsquashfs -no-progress -d "$rootfs" "$assets/ubuntu.squashfs"
    sudo install -d -m 700 "$rootfs/root/.ssh"
    sudo install -m 600 "$state/id_ed25519.pub" "$rootfs/root/.ssh/authorized_keys"
    # Replace the CI image's networking, test SSH keys and empty root password.
    sudo rm -f "$rootfs/etc/ssh/ssh_host_"* "$rootfs/etc/resolv.conf"
    sudo ssh-keygen -q -t ed25519 -N '' -f "$rootfs/etc/ssh/ssh_host_ed25519_key"
    sudo sed -i 's/^root:[^:]*:/root:!:/' "$rootfs/etc/shadow"
    sudo tee "$rootfs/etc/ssh/sshd_config" >/dev/null <<'EOF'
Port 22
HostKey /etc/ssh/ssh_host_ed25519_key
PermitRootLogin prohibit-password
PasswordAuthentication no
KbdInteractiveAuthentication no
PermitEmptyPasswords no
PubkeyAuthentication yes
UsePAM yes
AllowUsers root dev
Subsystem sftp internal-sftp
EOF
    prepare_network "$rootfs"
    sudo cat "$rootfs/etc/ssh/ssh_host_ed25519_key.pub" > "$state/guest-host-key.pub"
    awk -v host="$guest" '{print host, $1, $2}' "$state/guest-host-key.pub" > "$state/known_hosts"
    mkdir -p "$jail"
    cp "$assets/vmlinux" "$jail/vmlinux"
    truncate -s "${VM_DISK_GIB:-20}G" "$jail/rootfs.ext4"
    sudo mkfs.ext4 -q -F -d "$rootfs" "$jail/rootfs.ext4"
    sudo chown "$(id -u):$(id -g)" "$jail/rootfs.ext4"
    configure_instance
    # Only the completed disk is needed after mkfs; preserve failed builds for diagnosis.
    sudo rm -rf -- "$build"
}

configure_instance() {
    awk -v host="$guest" '{print host, $1, $2}' "$state/guest-host-key.pub" > "$state/known_hosts"
    "$python" - "$jail/vm.json" "$VM_CPUS" "$VM_MEMORY_MIB" "$tap" "$guest_mac" <<'PY'
import json, sys
path, cpus, memory, tap, mac = sys.argv[1:]
with open(path, 'w') as f:
    json.dump({
        'boot-source': {'kernel_image_path': '/vmlinux', 'boot_args':
            'console=ttyS0 reboot=k panic=1 pci=off root=/dev/vda rw net.ifnames=0 ipv6.disable=1'},
        'drives': [{'drive_id': 'rootfs', 'path_on_host': '/rootfs.ext4',
                    'is_root_device': True, 'is_read_only': False}],
        'machine-config': {'vcpu_count': int(cpus), 'mem_size_mib': int(memory)},
        'network-interfaces': [{'iface_id': 'eth0', 'host_dev_name': tap,
                                'guest_mac': mac}],
    }, f, indent=2)
PY
    cat > "$state/ssh_config" <<EOF
Host root dev
    HostName $guest
    IdentityFile "$state/id_ed25519"
    IdentitiesOnly yes
    UserKnownHostsFile "$state/known_hosts"
    StrictHostKeyChecking yes
    BatchMode yes
    ServerAliveInterval 15
    ForwardAgent no
Host root
    User root
Host dev
    User dev
EOF
}

dependency_fingerprint() { "$python" "$lib/config.py" fingerprint; }

select_base() {
    base_key=$(dependency_fingerprint host) || return 1
    image_pool=$base/bases/$base_key
    [[ $image_pool == "$(realpath -m -- "$image_pool")" ]] || fail 'base directory must not contain symlinks'
    if [[ ! -e $image_pool/base-image ]]; then
        local legacy
        legacy=$("$python" "$lib/config.py" legacy-base) || return 1
        if [[ -n $legacy ]]; then
            "$python" "$lib/bases.py" migrate "$image_pool" "$legacy" "$base_key" || return 1
        fi
    fi
}

reuse_base() {
    [[ -e $image_pool/base-image ]] || return 1
    local image file
    image=$(realpath -e -- "$image_pool/base-image") || fail 'cannot resolve cached base'
    [[ -f $image/dependencies.sha256 && $(cat "$image/dependencies.sha256") == "$base_key" ]] \
        || fail 'cached base fingerprint is invalid; inspect it or use base --rebuild'
    for file in rootfs.ext4 vmlinux firecracker jailer; do
        [[ -f $image/$file ]] || fail "cached base is missing $file; inspect it or use base --rebuild"
    done
    printf 'Reusing prepared base: %s\n' "$image"
}

run_hook() {
    local hook
    hook=$("$python" "$lib/config.py" "$1") || return 1
    [[ -n $hook ]] || return 0
    # Keep script input separate so subprocesses cannot consume later commands.
    local prefix=
    if [[ $1 == setup ]] && (( proxy_http )); then prefix='. /etc/profile.d/microvm-proxy.sh && '; fi
    ssh_guest dev "${prefix}"'cd /home/dev/workspace/.worktrees/codex && export MICROVM_WORKSPACE=$PWD MICROVM_REPOS=/home/dev/repos && exec bash -e /dev/fd/3 3<&0 </dev/null' \
        < "$repo/.microvm.d/$hook"
}

validate_image_paths() {
    # Never follow guest-controlled directory symlinks into the host during offline edits.
    sudo "$python" - "$1" <<'PY'
from pathlib import Path
import sys
root = Path(sys.argv[1]).resolve(strict=True)
for name in ('home', 'root', 'tmp', 'var', 'var/tmp', 'var/log', 'var/lib',
             'var/lib/dbus', 'var/lib/systemd', 'var/lib/docker',
             'var/lib/docker/network', 'var/lib/docker/network/files',
             'etc', 'etc/ssh', 'etc/systemd', 'etc/systemd/network',
             'etc/systemd/system', 'etc/systemd/system/multi-user.target.wants'):
    path = root / name
    if path.is_symlink() or not path.resolve().is_relative_to(root):
        sys.exit(f'Refusing guest directory symlink: {name}')
PY
}

sanitize_image() {
    local rootfs=$1
    validate_image_paths "$rootfs"
    sudo "$python" - "$rootfs" <<'PY'
from pathlib import Path
import shutil, sys
root = Path(sys.argv[1])
for name, mode in (('home', 0o755), ('root', 0o700), ('tmp', 0o1777),
                   ('var/tmp', 0o1777), ('var/log', 0o755)):
    path = root / name
    if path.exists():
        shutil.rmtree(path)
    path.mkdir(mode=mode, parents=True)
    path.chmod(mode)
for path in (root / 'etc/ssh').glob('ssh_host_*'):
    path.unlink()
for name in ('etc/machine-id', 'var/lib/dbus/machine-id', 'var/lib/systemd/random-seed',
             'var/lib/docker/engine-id', 'var/lib/docker/key.json',
             'var/lib/docker/network/files/local-kv.db'):
    (root / name).unlink(missing_ok=True)
for service in ('microvm-tern-session.service', 'microvm-tern-remote.service'):
    for folder in ('etc/systemd/system', 'etc/systemd/system/multi-user.target.wants'):
        (root / folder / service).unlink(missing_ok=True)
(root / 'etc/machine-id').write_text('')
(root / 'etc/machine-id').chmod(0o644)
PY
}

edit_image() (
    local disk=$1 operation=$2 rootfs
    rootfs=$(mktemp -d "$state/mount.XXXXXX")
    # If unmount fails, keep the directory and image for diagnosis.
    trap 'if sudo umount -- "$rootfs"; then rmdir -- "$rootfs"; fi' EXIT
    sudo mount -t ext4 -o loop,nodev,nosuid,noexec -- "$disk" "$rootfs"
    "$operation" "$rootfs"
    sudo umount -- "$rootfs"
    trap - EXIT
    rmdir -- "$rootfs"
)

initialize_clone() {
    local rootfs=$1 uid gid
    validate_image_paths "$rootfs"
    read -r uid gid < <(sudo "$python" - "$rootfs/etc/passwd" <<'PY'
import sys
for line in open(sys.argv[1]):
    fields = line.rstrip().split(':')
    if fields[0] == 'dev':
        print(fields[2], fields[3])
        break
else:
    sys.exit('Base image has no dev user')
PY
    )
    [[ $uid =~ ^[0-9]+$ && $gid =~ ^[0-9]+$ ]] || fail 'invalid dev identity in base'
    sudo install -d -m 700 "$rootfs/root/.ssh"
    sudo install -d -m 700 -o "$uid" -g "$gid" "$rootfs/home/dev" \
        "$rootfs/home/dev/.ssh" "$rootfs/home/dev/.codex"
    sudo install -m 600 "$state/id_ed25519.pub" "$rootfs/root/.ssh/authorized_keys"
    sudo install -m 600 -o "$uid" -g "$gid" "$state/id_ed25519.pub" "$rootfs/home/dev/.ssh/authorized_keys"
    sudo ssh-keygen -q -t ed25519 -N '' -f "$rootfs/etc/ssh/ssh_host_ed25519_key"
    sudo cat "$rootfs/etc/ssh/ssh_host_ed25519_key.pub" > "$state/guest-host-key.pub"
    # These files are recreated rather than following possible guest symlinks.
    sudo rm -f -- "$rootfs/etc/hostname" "$rootfs/etc/hosts" "$rootfs/etc/resolv.conf" \
        "$rootfs/etc/systemd/network/10-microvm.network"
    printf '%s\n' "$name" | sudo tee "$rootfs/etc/hostname" >/dev/null
    printf '127.0.0.1 localhost\n127.0.1.1 %s\n' "$name" | sudo tee "$rootfs/etc/hosts" >/dev/null
    sudo chmod 644 "$rootfs/etc/hostname" "$rootfs/etc/hosts"
    prepare_network "$rootfs"
}

clone_image() {
    local image
    image=$(realpath -e -- "$image_pool/base-image")
    [[ $(dependency_fingerprint host) == "$(cat "$image/dependencies.sha256")" ]] \
        || fail 'dependencies differ from the base; refresh it with base --repo PATH'
    if [[ -n ${VM_DISK_GIB:-} ]]; then
        [[ $(stat -c %s "$image/rootfs.ext4") == "$((VM_DISK_GIB * 1024 * 1024 * 1024))" ]] \
            || fail 'VM_DISK_GIB must match the base size for clones; rebuild the base to change it'
    fi
    [[ ! -e $jail/rootfs.ext4 && ! -e $state/id_ed25519 ]] \
        || fail 'partial image/key already exists; inspect it before retrying (nothing overwritten)'
    # A failed sudo prompt must leave the worker safe to retry by name.
    sudo -v
    mkdir -p "$jail" "$state/bin"
    # Fail instead of silently doing a slow full copy on a filesystem without reflinks.
    cp --reflink=always -- "$image/rootfs.ext4" "$jail/rootfs.ext4" \
        || fail 'CoW clone failed; base and instances must share a reflink-capable filesystem'
    chmod 600 "$jail/rootfs.ext4"
    cp -- "$image/vmlinux" "$jail/vmlinux"
    install -m 700 "$image/firecracker" "$state/bin/firecracker"
    install -m 700 "$image/jailer" "$state/bin/jailer"
    ssh-keygen -q -t ed25519 -N '' -f "$state/id_ed25519"
    edit_image "$jail/rootfs.ext4" initialize_clone
    configure_instance
    printf 'Cloned prepared base; dependency caches inherited.\n'
}

provision() {
    ssh_guest root bash -s <<'GUEST'
set -euo pipefail
export DEBIAN_FRONTEND=noninteractive
apt-get update
apt-get install -y --no-install-recommends ca-certificates curl gnupg git make sudo tmux rsync python3 systemd-timesyncd
systemctl enable --now systemd-timesyncd
if ! id dev >/dev/null 2>&1; then useradd --create-home --shell /bin/bash dev; fi
usermod -aG sudo dev
printf 'dev ALL=(ALL) NOPASSWD:ALL\n' > /etc/sudoers.d/microvm-dev
chmod 440 /etc/sudoers.d/microvm-dev
install -d -m 700 -o dev -g dev /home/dev/.ssh /home/dev/.codex
install -m 600 -o dev -g dev /root/.ssh/authorized_keys /home/dev/.ssh/authorized_keys
GUEST
    if (( docker )); then install_docker; fi
    if (( codex )); then install_codex; fi
    "$python" "$lib/config.py" packages | ssh_guest root 'xargs -0 -r apt-get install -y --no-install-recommends --'
}

install_docker() {
    ssh_guest root bash -s <<'GUEST'
set -euo pipefail
export DEBIAN_FRONTEND=noninteractive
install -m 0755 -d /etc/apt/keyrings
curl --fail --show-error --location https://download.docker.com/linux/ubuntu/gpg -o /etc/apt/keyrings/docker.asc
gpg --show-keys --with-colons /etc/apt/keyrings/docker.asc | grep -q '^fpr:::::::::9DC858229FC7DD38854AE2D88D81803C0EBFCD88:'
printf '%s\n' 'deb [arch=amd64 signed-by=/etc/apt/keyrings/docker.asc] https://download.docker.com/linux/ubuntu noble stable' > /etc/apt/sources.list.d/docker.list
apt-get update
apt-get install -y --no-install-recommends docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
systemctl enable --now docker
usermod -aG docker dev
GUEST
}

install_codex() {
    ssh_guest root bash -s <<'GUEST'
set -euo pipefail
install -d -m 755 /opt/codex
runtime=$(mktemp -d /opt/codex/0.167.0.XXXXXX)
curl --fail --show-error --location --proto '=https' --tlsv1.2 \
    --connect-timeout 15 --max-time 600 \
    https://github.com/openai/codex/releases/download/rust-v0.167.0/codex-package-x86_64-unknown-linux-musl.tar.gz \
    -o "$runtime/package.tar.gz"
printf '%s  %s\n' 3bbf75e83de6b58aed28f2cf6e33ad423ec31fd4700a1457b94be557ea5a7c6e "$runtime/package.tar.gz" | sha256sum --check --status
tar -xzf "$runtime/package.tar.gz" -C "$runtime"
for binary in codex codex-code-mode-host codex-exec-server; do
    test -x "$runtime/bin/$binary"
done
chmod 755 "$runtime"
for binary in codex codex-code-mode-host codex-exec-server; do
    ln -sfn "$runtime/bin/$binary" "/usr/local/bin/$binary"
done
rm "$runtime/package.tar.gz"
codex --version
GUEST
}

copy_checkout() {
    copy_one_checkout "$repo" /home/dev/workspace workspace
    local label source
    while IFS= read -r -d '' label && IFS= read -r -d '' source; do
        copy_one_checkout "$source" "/home/dev/repos/$label" "$label"
    done < <("$python" "$lib/config.py" repositories)
}

copy_one_checkout() {
    local repo=$1 destination=$2 snapshot=$state/snapshots/$3
    [[ ! -f $snapshot/copied ]] || return 0
    mkdir -p "$snapshot"
    # The bundle gives the guest its own Git database, including linked-worktree sources.
    git -C "$repo" bundle create "$snapshot/repo.bundle" --all
    git -C "$repo" rev-parse HEAD > "$snapshot/repo-head"
    (
        cd "$repo"
        git ls-files --cached --others --exclude-standard -z |
            while IFS= read -r -d '' path; do
                if [[ -e $path || -L $path ]]; then printf '%s\0' "$path"; fi
            done |
            tar --null --verbatim-files-from --no-recursion -T - -czf "$snapshot/checkout.tar.gz"
    )
    "$python" - "$repo" "$name" > "$snapshot/git-config.json" <<'PY'
import json, re, subprocess, sys
from urllib.parse import urlsplit
repo, name = sys.argv[1:]
def git(*args):
    result = subprocess.run(['git', '-C', repo, *args], capture_output=True, text=True)
    return result.stdout.strip() if result.returncode == 0 else ''
url = git('remote', 'get-url', 'origin')
path = ''
if url.startswith('git@github.com:'):
    path = url.removeprefix('git@github.com:')
elif url.startswith(('https://', 'ssh://')):
    parsed = urlsplit(url)
    if parsed.hostname == 'github.com':
        path = parsed.path.lstrip('/')
path = path.rstrip('/').removesuffix('.git')
remote = f'https://github.com/{path}.git' if re.fullmatch(r'[\w.-]+/[\w.-]+', path, re.ASCII) else ''
json.dump({'name': git('config', 'user.name'), 'email': git('config', 'user.email'),
           'remote': remote, 'branch': f'codex/{name}'}, sys.stdout)
PY
    scp -F "$state/ssh_config" "$snapshot/repo.bundle" "$snapshot/repo-head" "$snapshot/checkout.tar.gz" "$snapshot/git-config.json" dev:/home/dev/
    ssh_guest dev "env MICROVM_DESTINATION=$destination bash -s" <<'GUEST'
set -euo pipefail
checkout=$MICROVM_DESTINATION
test ! -e "$checkout" || { echo 'Guest checkout exists; refusing to overwrite it' >&2; exit 1; }
mkdir -p "$(dirname "$checkout")"
git clone /home/dev/repo.bundle "$checkout"
cd "$checkout"
printf '/.worktrees/\n' >> .git/info/exclude
git checkout --detach "$(cat /home/dev/repo-head)"
# This is a new clone: replace its tracked files with the exact current working tree.
git ls-files -z | xargs -0 -r rm -f --
tar -xzf /home/dev/checkout.tar.gz
branch=$(python3 -c 'import json; print(json.load(open("/home/dev/git-config.json"))["branch"])')
base_branch=$branch
suffix=0
while git show-ref --verify --quiet "refs/heads/$branch"; do
    suffix=$((suffix + 1))
    branch=$base_branch-$suffix
done
git worktree add .worktrees/codex -b "$branch" HEAD
# Carry the supplied uncommitted files into the dedicated task worktree as well.
git -C .worktrees/codex ls-files -z | (cd .worktrees/codex && xargs -0 -r rm -f --)
tar -xzf /home/dev/checkout.tar.gz -C .worktrees/codex
git remote remove origin
python3 - <<'PY'
import json, subprocess
config = json.load(open('/home/dev/git-config.json'))
for key in ('name', 'email'):
    if config[key]:
        subprocess.run(['git', 'config', f'user.{key}', config[key]], check=True)
if config['remote']:
    subprocess.run(['git', 'remote', 'add', 'origin', config['remote']], check=True)
PY
rm /home/dev/repo.bundle /home/dev/repo-head /home/dev/checkout.tar.gz /home/dev/git-config.json
GUEST
    touch "$snapshot/copied"
}

ensure_github_cli() {
    ssh_guest root bash -s <<'GUEST'
set -euo pipefail
if ! command -v gh >/dev/null; then
    apt-get update
    DEBIAN_FRONTEND=noninteractive apt-get install -y --no-install-recommends gh
fi
GUEST
}

copy_github_auth() {
    if ! command -v gh >/dev/null || ! gh auth token --hostname github.com >/dev/null 2>&1; then
        printf 'No host GitHub login available. Inside the guest run: gh auth login --hostname github.com\n'
        return
    fi
    ensure_github_cli
    # Keep tokens off argv, host artifacts and logs; only send them through encrypted stdin.
    gh auth token --hostname github.com | ssh_guest dev 'umask 077
install -d -m 700 /home/dev/.config/gh
gh auth login --hostname github.com --git-protocol https --with-token
gh auth setup-git --hostname github.com'
}

prepare_base() (
    select_base
    mkdir -p "$image_pool"
    exec 8> "$image_pool/base-image.lock"
    flock -n 8 || fail 'another base build is running'
    [[ -f $state/ready ]] || setup seed
    start
    [[ $(dependency_fingerprint host) == "$(cat "$state/dependencies.sha256")" ]] \
        || fail 'seed definition differs from this profile; use base with a fresh seed'
    ssh_guest dev bash -s <<'GUEST'
set -euo pipefail
status=0
tmux list-sessions >/dev/null 2>&1 || status=$?
test "$status" = 1 || { echo 'Seed has terminal tasks or unknown tmux state; preserved' >&2; exit 1; }
if test -f /usr/local/lib/microvm-tern/session.py; then
    session_status=0
    python3 /usr/local/lib/microvm-tern/session.py status || session_status=$?
    test "$session_status" = 1 || { echo 'Close Tern tasks before sealing a base; seed preserved' >&2; exit 1; }
fi
GUEST
    run_hook base
    [[ $(dependency_fingerprint host) == "$(cat "$state/dependencies.sha256")" ]] \
        || fail 'dependency inputs changed during base preparation; seed preserved; use a fresh seed'
    if (( docker )); then
        ssh_guest dev 'test -z "$(docker container ls -aq)" || { echo "Base hook must remove all containers before sealing" >&2; exit 1; }
printf "Retained Docker cache volumes:\n"; docker volume ls'
    fi
    if (( github_auth || proxy_github )); then ensure_github_cli; fi
    if (( proxy_github )); then
        ssh_guest root 'test -x /usr/bin/git && test -x /usr/bin/gh' || fail 'proxy GitHub requires stock /usr/bin/git and /usr/bin/gh'
    fi
    if (( tern )); then install_tern_runtime; fi
    local image fingerprint
    fingerprint=$(dependency_fingerprint host)
    stop
    mkdir -p "$image_pool/base-images"
    image=$(mktemp -d "$image_pool/base-images/image.XXXXXX")
    cp --reflink=always -- "$jail/rootfs.ext4" "$image/rootfs.ext4" \
        || fail 'CoW copy failed; base and instances must share a reflink-capable filesystem'
    edit_image "$image/rootfs.ext4" sanitize_image
    cp -- "$jail/vmlinux" "$image/vmlinux"
    cp -- "$state/bin/firecracker" "$state/bin/jailer" "$image/"
    printf '%s\n' "$fingerprint" > "$image/dependencies.sha256"
    "$python" "$lib/bases.py" record "$image" "$fingerprint" "$name"
    chmod 400 "$image/manifest.json"
    chmod 400 "$image/rootfs.ext4" "$image/vmlinux" "$image/dependencies.sha256"
    chmod 500 "$image/firecracker" "$image/jailer"
    # Publishing one pointer keeps concurrent clones on a complete immutable generation.
    ln -s -- "$image" "$image/current"
    mv -Tf -- "$image/current" "$image_pool/base-image"
    printf 'Prepared base: %s\nSeed %s is stopped and preserved. New workers inherit prepared dependencies.\n' "$image" "$name"
)

configure_guest_codex() {
    ssh_guest dev bash -s <<'GUEST'
set -euo pipefail
umask 077
config=/home/dev/.codex/config.toml
auth_setting='cli_auth_credentials_store = "file"'
# Upgrade only the original launcher default.
if [[ -L $config ]] || { [[ -e $config ]] && ! cmp -s "$config" <(printf '%s\n' "$auth_setting"); }; then
    exit 0
fi
temp=$(mktemp "$config.XXXXXX")
trap 'rm -f -- "$temp"' EXIT
printf '%s\n\n[projects."/home/dev/workspace"]\ntrust_level = "trusted"\n' "$auth_setting" > "$temp"
mv -T -- "$temp" "$config"
GUEST
}

setup() {
    if [[ -f $state/ready ]]; then
        printf 'Guest already prepared; its checkout, disk and credentials were preserved.\n'
        return
    fi
    select_base
    local expected_fingerprint
    expected_fingerprint=$(dependency_fingerprint host)
    if [[ -f $state/image-prepared ]]; then
        [[ -f $state/image-definition.sha256 && $(cat "$state/image-definition.sha256") == "$expected_fingerprint" ]] \
            || fail 'partially prepared worker has an unknown or different image definition; preserved; use the original settings or a new NAME'
    fi
    [[ -e $image_pool/base-image || ${1:-} == seed ]] \
        || fail 'prepare shared dependencies first: microvm base --repo PATH'
    if [[ ! -f $state/image-prepared ]]; then
        if [[ -e $image_pool/base-image && ${1:-} != seed ]]; then
            clone_image
            touch "$state/provisioned"
        else
            prepare_image
        fi
        printf '%s\n' "$expected_fingerprint" > "$state/image-definition.sha256"
        touch "$state/image-prepared"
    fi
    start
    if [[ ! -f $state/provisioned ]]; then
        provision
        touch "$state/provisioned"
    fi
    if [[ ! -f $state/checkout-copied ]]; then
        copy_checkout
        touch "$state/checkout-copied"
    fi
    if (( codex )); then configure_guest_codex; fi
    if [[ ${1:-} != seed ]]; then
        connect_proxy
        if (( codex_auth )); then
        local auth=${CODEX_HOME:-$HOME/.codex}/auth.json auth_status=0
        if [[ -s $auth ]]; then
            # Copy once, never replace guest credentials that may have refreshed independently.
            ssh_guest dev test -s /home/dev/.codex/auth.json || auth_status=$?
            case "$auth_status" in
                0) ;;
                1) ssh_guest dev 'umask 077; cat > /home/dev/.codex/auth.json' < "$auth" ;;
                *) fail 'could not inspect guest Codex login; existing credentials preserved' ;;
            esac
            ssh_guest dev codex login status
        else
            printf 'No file-based host login; inside the guest run: codex login --device-auth\n'
        fi
        fi
        if (( github_auth )); then copy_github_auth; fi
        run_hook setup
    fi
    if (( docker )); then ssh_guest dev 'docker info --format "Guest Docker: {{.ServerVersion}}" && docker compose version'; fi
    if (( codex )); then ssh_guest dev codex --version; fi
    [[ $(dependency_fingerprint host) == "$expected_fingerprint" ]] \
        || fail 'dependency inputs changed during setup; worker preserved for inspection'
    printf '%s\n' "$expected_fingerprint" > "$state/dependencies.sha256"
    touch "$state/ready"
    printf 'Setup prepared. Connect with: microvm ssh %s\n' "$name"
    if [[ ! -e $image_pool/base-image ]]; then
        printf 'Prepare shared dependencies once: microvm base %s\n' "$name"
    fi
}

launch_agent() {
    if (( tern )); then restore_tern_agent; fi
    local session_status=0
    ssh_guest dev 'if test -f /home/dev/.codex/microvm-terminal-tern; then
python3 /usr/local/lib/microvm-tern/session.py status codex
else tmux has-session -t codex 2>/dev/null; fi' || session_status=$?
    case "$session_status" in
        0)
            [[ -z $prompt ]] || fail 'Codex session already exists; attach with codex NAME instead of replacing its prompt'
            return ;;
        1) ;;
        *) fail 'could not inspect Codex session; existing prompt preserved' ;;
    esac
    if [[ -n $prompt ]]; then
        ssh_guest dev 'rm -f /home/dev/.codex/microvm-prompt.used'
        printf '%s' "$prompt" | ssh_guest dev 'umask 077; cat > /home/dev/.codex/microvm-prompt.txt'
    else
        ssh_guest dev 'umask 077; touch /home/dev/.codex/microvm-prompt.used
test -e /home/dev/.codex/microvm-prompt.txt || : > /home/dev/.codex/microvm-prompt.txt'
    fi
    local -a runner_args=()
    if (( proxy_http )); then runner_args=(-- http); fi
    ssh_guest dev bash -s "${runner_args[@]}" <<'GUEST'
set -euo pipefail
cat > /home/dev/.codex/microvm-run <<'RUNNER'
#!/usr/bin/env bash
set -euo pipefail
args=(resume --last)
if [[ -s /home/dev/.codex/microvm-prompt.txt && ! -e /home/dev/.codex/microvm-prompt.used ]]; then
    IFS= read -r -d '' prompt < /home/dev/.codex/microvm-prompt.txt || true
    args=(-- "$prompt")
    touch /home/dev/.codex/microvm-prompt.used
fi
exec codex --sandbox danger-full-access --ask-for-approval never \
    -c 'projects."/home/dev/workspace".trust_level="trusted"' "${args[@]}"
RUNNER
if [[ ${1:-} == http ]]; then
    sed -i '3i. /etc/profile.d/microvm-proxy.sh' /home/dev/.codex/microvm-run
fi
chmod 700 /home/dev/.codex/microvm-run
if [[ -f /home/dev/.codex/microvm-terminal-tern ]]; then
    python3 /usr/local/lib/microvm-tern/session.py launch
else
    tmux new-session -d -s codex -c /home/dev/workspace/.worktrees/codex /home/dev/.codex/microvm-run
fi
GUEST
}

collect() {
    ssh_guest dev bash -s <<'GUEST'
set -euo pipefail
status=0
tmux list-sessions >/dev/null 2>&1 || status=$?
test "$status" = 1 || { echo 'Close terminal/tmux tasks before collecting; unknown or active state preserved' >&2; exit 1; }
if test -f /home/dev/.codex/microvm-terminal-tern; then
    session_status=0
    python3 /usr/local/lib/microvm-tern/session.py status || session_status=$?
    test "$session_status" = 1 || { echo 'Quit Codex and other Tern tasks before collecting; guest preserved' >&2; exit 1; }
fi
GUEST
    local results label source
    results=$(mktemp -d "$state/results.XXXXXX")
    collect_one /home/dev/workspace workspace "$results"
    while IFS= read -r -d '' label && IFS= read -r -d '' source; do
        collect_one "/home/dev/repos/$label" "$label" "$results"
    done < <("$python" "$lib/config.py" repositories)
    printf 'Collected results in %s (nothing applied to the host checkout).\n' "$results"
}

collect_one() {
    local checkout=$1 label=$2 results=$3
    local stock_path=
    if (( proxy_github )); then stock_path='PATH=/usr/bin:/bin '; fi
    ssh_guest dev "env ${stock_path}MICROVM_SOURCE=$checkout MICROVM_EXPORT=/home/dev/.codex/microvm-export/$label bash -s" <<'GUEST'
set -euo pipefail
mkdir -p "$MICROVM_EXPORT"
cd "$MICROVM_SOURCE/.worktrees/codex"
git bundle create "$MICROVM_EXPORT/repo.bundle" --all
git diff --binary HEAD > "$MICROVM_EXPORT/changes.patch"
git ls-files --others --exclude-standard -z |
    tar --null --verbatim-files-from --no-recursion -T - -czf "$MICROVM_EXPORT/untracked.tar.gz"
git status --short > "$MICROVM_EXPORT/status.txt"
git rev-parse HEAD > "$MICROVM_EXPORT/head.txt"
GUEST
    mkdir "$results/$label"
    local file
    for file in repo.bundle changes.patch untracked.tar.gz status.txt head.txt; do
        scp -F "$state/ssh_config" "dev:/home/dev/.codex/microvm-export/$label/$file" "$results/$label/"
    done
    cp "$state/snapshots/$label/repo-head" "$results/$label/base.txt"
}

open_shell() { ssh_guest -t dev 'cd /home/dev/workspace/.worktrees/codex && exec "$SHELL" -l'; }

attach_tmux() {
ssh_guest -t dev 'tmux -T extkeys \
                    set-option -s extended-keys on \; \
                    bind-key -n S-Enter if-shell -F "#{==:#{session_name},codex}" \
                        "send-keys C-j" "send-keys S-Enter" \; \
                    attach-session -t codex'
}

main() {
    local action=${1:-setup}
    if (( $# )); then shift; fi
    local name_given=0
    if (( $# )) && [[ $1 != --* ]]; then name=$1; name_given=1; shift; fi
    local source=$repo prompt_given=0 rebuild=0 detailed=0
    while (( $# )); do
        case "$1" in
            --prompt)
                (( $# >= 2 && prompt_given == 0 )) || fail '--prompt needs one value and may appear only once'
                prompt_given=1
                if [[ $2 == - ]]; then
                    if [[ -t 0 ]]; then
                        local line
                        printf 'Enter the task, then press Enter followed by Ctrl-D to launch (Ctrl-C cancels):\n' >&2
                        while IFS= read -e -r line; do prompt+="$line"$'\n'; done
                    elif IFS= read -r -d '' prompt; then
                        fail 'prompt must be text without NUL bytes'
                    fi
                else prompt=$2; fi
                [[ $prompt =~ [^[:space:]] ]] || fail 'prompt must not be empty'
                shift 2 ;;
            --rebuild)
                (( rebuild == 0 )) || fail '--rebuild may appear only once'
                rebuild=1; shift ;;
            --long)
                (( detailed == 0 )) || fail '--long may appear only once'
                detailed=1; shift ;;
            --repo)
                (( $# >= 2 )) || fail '--repo needs a checkout path'
                source=$repo # The public command has already resolved and validated --repo.
                shift 2 ;;
            *) fail "unknown option: $1 (see --help)" ;;
        esac
    done
    case "$action" in
        -h|--help) usage; return ;;
        setup|base|check|start|ssh|codex|run|collect|list|stop|delete|status) ;;
        *) fail "unknown action: $action (see --help)" ;;
    esac
    [[ $action == base || $rebuild == 0 ]] || fail '--rebuild is only valid with base'
    [[ $action == list || $detailed == 0 ]] || fail '--long is only valid with list'
    [[ $action == run || $action == codex || $prompt_given == 0 ]] || fail '--prompt is only valid with run or codex'
    [[ $action != delete || $name_given == 1 ]] || fail 'delete requires an explicit NAME; guest disks are permanently removed'
    [[ $base == /* && $base != *$'\n'* && $base != *'"'* ]] || fail 'MICROVM_STATE_DIR must be an absolute path without quotes or newlines'
    [[ $base == "$(realpath -m -- "$base")" ]] || fail 'state path must be canonical, without symlinks or ..'
    if [[ $action == check ]]; then check; return; fi
    if [[ $action == list ]]; then
        (( name_given == 0 )) || fail 'use list without a worker name'
        list_instances "$detailed"; return
    fi
    local auto_name=0
    if [[ $name_given == 0 && ( $action == setup || $action == run || $action == base ) ]]; then
        auto_name=1
    else
        select_instance "$name"
    fi
    repo=$source
    if [[ $action == status ]]; then
        if running; then printf '%s: Guest running.\n' "$name"; else printf '%s: Guest stopped.\n' "$name"; fi
        if [[ -f $state/proxy-worker && -f $state/profile.json ]]; then proxy_command status; fi
        return
    fi
    if (( auto_name == 0 )) && [[ $action != check ]]; then
        [[ $name_given == 1 ]] || fail 'this lifecycle action requires NAME (use list to find workers)'
    fi
    # Reconnect and teardown use the profile saved with the worker, independent of cwd.
    if [[ -f $state/profile.json && $action != base ]]; then
        MICROVM_PROFILE=$(cat "$state/profile.json")
        export MICROVM_PROFILE
        settings=$("$python" "$lib/config.py" shell) || return 1
        eval "$settings"
    fi
    if (( proxy_http || proxy_github )) && [[ $action =~ ^(run|setup|start|ssh|codex)$ ]]; then
        [[ ! -f $state/seed ]] || fail 'this is a base seed without gateway access, use a fresh worker NAME'
        (( name_given )) || fail 'agent-proxy requires an explicit worker NAME'
        [[ $action != start || -f $state/ready ]] || fail "finish microvm setup $name before starting this proxy worker"
        local modes=
        if (( proxy_http )); then modes=http; fi
        if (( proxy_github )); then modes=${modes:+http,}github; fi
        [[ ${MICROVM_AGENT_PROXY:-} == "$name:$modes" ]] ||
            fail "review gateway access and set MICROVM_AGENT_PROXY=$name:$modes for this worker"
    fi
    if [[ $action == run ]]; then
        (( codex == 1 || prompt_given == 0 )) || fail '--prompt requires codex = true'
    fi
    VM_CPUS=${VM_CPUS:-$default_cpus}
    VM_MEMORY_MIB=${VM_MEMORY_MIB:-$default_memory_mib}
    if [[ $action == base ]]; then VM_DISK_GIB=${VM_DISK_GIB:-$default_disk_gib}; fi
    number VM_CPUS "$VM_CPUS" 1 32
    number VM_MEMORY_MIB "$VM_MEMORY_MIB" 2048 65536
    number VM_DISK_GIB "${VM_DISK_GIB:-20}" 16 1024
    if [[ ( $action == stop || $action == delete ) && ! -d $state ]]; then printf 'Guest absent/stopped.\n'; return; fi
    if [[ $action == base || ( ( $action == setup || $action == run ) && ! -f $state/ready ) ]]; then
        select_base
    fi
    if [[ $action == base && $rebuild == 0 && $name_given == 0 ]] && reuse_base; then return; fi
    if [[ ( $action == setup || $action == run ) && ! -e $image_pool/base-image ]] \
        && { (( auto_name )) || [[ ! -f $state/ready ]]; }; then
        local base_command
        printf -v base_command 'microvm base --repo %q' "$repo"
        if (( auto_name == 0 )) && [[ -d $state ]]; then
            printf 'Worker %s was left unchanged. Inspect: microvm status %s\n' "$name" "$name" >&2
        fi
        fail "No matching dependency base. No VM was created or started by this command.
Run: $base_command"
    fi
    if [[ $action != stop && $action != delete ]]; then check >/dev/null; fi
    if (( tern )) && [[ $action == run || $action == codex ]]; then check_local_tern; fi
    if (( tern )) && [[ $action == base ]]; then check_tern_runtime; fi
    if [[ $action == codex ]]; then (( codex )) || fail 'worker has Codex disabled; use ssh NAME'; fi
    umask 077
    if (( auto_name )); then reserve_random_instance; fi
    if [[ $action == run || $action == setup || $action == base ]]; then
        printf 'Worker: %s\n' "$name"
    fi
    mkdir -p "$state"
    chmod 700 "$state"
    exec 9> "$state/lock"
    flock -n 9 || fail 'another launcher command is running'
    if [[ $action != base && -f $state/profile.json && $(cat "$state/profile.json") != "$MICROVM_PROFILE" ]]; then
        fail 'worker profile changed while acquiring the lock, retry the command'
    fi
    # A lost profile is not permission to adopt an existing disk into a
    # different project or silently drop an approved worker's saved modes.
    if [[ $action =~ ^(setup|run|start|ssh|codex)$ ]]; then
        if [[ -e $state/proxy-worker ]] && ! (( proxy_http || proxy_github )); then
            fail 'proxy worker profile missing or inconsistent, restore it or use a fresh NAME'
        fi
        if (( proxy_http || proxy_github )) && [[ ! -f $state/profile.json &&
                ( -e $state/ready || -e $state/image-prepared || -e $state/ssh_config || -d $jail ) ]]; then
            fail 'cannot share a gateway with an existing worker without its saved profile'
        fi
    fi
    if [[ $action != delete ]]; then
        trap 'worker_exit_status=$?
if (( proxy_pending )) && [[ -f $state/proxy-starting ]]; then
    proxy_command stop || true
fi
if (( worker_exit_status != 0 )); then
    printf "Worker %s: command failed; state preserved.\nInspect: microvm status %s\n" "$name" "$name" >&2
fi' EXIT
    fi
    if [[ $action == setup || $action == run || $action == base ]]; then
        if [[ $action == base ]]; then
            [[ ! -e $state/proxy-worker && ! -e $state/proxy.pid && ! -S $state/proxy.sock ]] ||
                fail 'cannot seal a proxy worker as a base, use a fresh seed'
            if [[ -f $state/profile.json && ! -f $state/seed ]]; then
                local saved_proxy
                saved_proxy=$("$python" -I "$lib/config.py" proxy-enabled "$state/profile.json")
                (( !saved_proxy )) || fail 'cannot seal a proxy worker as a base, use a fresh seed'
            elif (( proxy_http || proxy_github )) && [[ ! -e $state/seed ]]; then
                ( set -C; : > "$state/seed" )
            fi
        elif (( proxy_http || proxy_github )) && [[ ! -e $state/proxy-worker ]]; then
            ( set -C; : > "$state/proxy-worker" )
        fi
        if [[ ! -f $state/profile.json ]]; then
            printf '%s\n' "$MICROVM_PROFILE" > "$state/profile.json"
            date -u '+%Y-%m-%dT%H:%M:%SZ' > "$state/created-at"
        fi
        reserve_network
    fi
    case "$action" in
        setup)
            setup
            if (( (proxy_http || proxy_github) && !proxy_ready )) && [[ ! -f $state/seed ]]; then
                start
                connect_proxy
            fi
            proxy_success ;;
        base) prepare_base ;;
        start) start; connect_proxy; proxy_success ;;
        stop) stop ;;
        delete) delete_instance ;;
        run)
            setup
            start
            connect_proxy
            printf '\nWorker %s is running.\nShell: microvm ssh %s\n' "$name" "$name"
            if (( codex )); then printf 'Codex: microvm codex %s\n' "$name"; fi
            printf 'Stop: microvm stop %s\n\n' "$name"
            if (( codex )); then
                if (( tern )); then check_legacy_agent; prepare_tern; fi
                launch_agent
            fi
            proxy_success
            flock -u 9
            if (( tern )); then connect_tern
            elif (( codex )); then attach_tmux
            else open_shell; fi
            ;;
        collect)
            [[ -f $state/ready ]] || fail 'run setup first'
            start
            collect ;;
        ssh|codex)
            [[ -f $state/ready ]] || fail 'run setup first'
            start
            connect_proxy
            if [[ $action == codex ]] && (( tern )); then
                check_legacy_agent
                prepare_tern
                launch_agent
                proxy_success
                flock -u 9
                connect_tern
                return
            fi
            if [[ $action == codex ]]; then launch_agent; elif (( codex )); then configure_guest_codex; fi
            # Interactive sessions must not hold the lifecycle lock.
            proxy_success
            flock -u 9
            if [[ $action == ssh ]]; then open_shell; else attach_tmux; fi
            ;;
    esac
}

if [[ ${BASH_SOURCE[0]} == "$0" ]]; then main "$@"; fi
