# What a worker can access

Only run trusted projects. Read the profile and both hooks first. Guest
`dev` has passwordless sudo. Codex runs with full guest access and no approval
prompts. A worker with internet access can send out anything it can read.

## Source and storage

Each snapshot includes Git history across refs, tracked modifications, deletions
and non-ignored untracked files. Check every configured checkout for secrets,
including past commits. The guest has its own disk and Git database. It receives
no host filesystem mount or host Docker socket.

Treat the [state directory](installation.md#storage-and-host-state) as sensitive.
Stopping a worker leaves its disk and logins intact. Base builds receive source
and run trusted hooks even though automatic login transfer happens only on workers.
Cleaning the base filesystem does not guarantee forensic erasure.

## Login transfer

Login transfer is opt-in. `codex_auth` copies `${CODEX_HOME:-~/.codex}/auth.json`
once through authenticated SSH, leaving refreshed worker credentials alone.
Without it, log in inside the guest. Concurrent copied logins can require a fresh
login after token rotation. `github_auth` sends the host `gh` token over encrypted
stdin. No token is placed in argv or printed. It inherits the host token's scope.
Git author settings and a credential-free GitHub HTTPS origin are copied. Other
origin hosts are omitted. Configure them inside the guest if needed.

## Gateway sharing

[Agent-proxy](agent-proxy.md) can expose selected host loopback services
through worker SSH reverse forwards. Every process in an approved VM shares
the gateway's privileges. The local GitHub CONNECT password is sensitive.
HTTP audit covers clients that use the proxy. Direct traffic remains possible.

## Network access

Networking uses owned TAPs `mvfcN`, firewall chains `MVFC_N` and separate /30
subnets in `192.168.224.0/20`, supporting 1,023 reserved workers.
Route overlaps are refused. Guests may reach the public internet but cannot
initiate connections to the host or common private/special IPv4 destinations.
IPv6 is disabled and blocked at the host TAP. The launcher never changes global
forwarding settings or firewall policy. Other host-routed public or special LAN
ranges require your own host policy.

## Tern and SSH

Tern creates a dedicated unencrypted laptop key in `~/.ssh/microvm-firecracker/`
and adds an owned SSH include scoped to `192.168.224.*` through `192.168.239.*`.
It preserves existing SSH configuration and saves a backup before adding the
include. Personal private keys and SSH agents are not forwarded. The guest gets
only the public key. Host identity is verified over the launcher's authenticated
SSH channel. Tern uses native UDP 8376 with relays disabled. Worker deletion
removes its local Tern registration, while retaining the shared laptop key.
Plain SSH/tmux profiles do not touch laptop SSH configuration.

[Back to the README](../README.md)
