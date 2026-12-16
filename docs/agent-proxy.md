# Share a managed agent-proxy gateway with a worker

Use this for HTTP destination auditing or GitHub App access without copying
your host GitHub login. Both modes default to off. The host operator manages
[agent-proxy](https://github.com/dsolsona/agent-proxy) separately.

## Decide what to share

Every process in an approved worker can use the forwarded capabilities.
Guest dev has sudo. All workers connected to a given gateway share its policy,
audit identity and privileges. In particular, the GitHub password allows use
of **all** repositories and operations granted by that gateway. It can appear
in child process environments. Treat it like a credential. Review the base,
all checkouts, hooks, history and requested grants first. Use separate gateway
trust boundaries if workers must have different privileges.

HTTP sets `HTTP_PROXY`, `HTTPS_PROXY` and their lowercase equivalents to
`http://127.0.0.1:3128` for setup hooks, login shells and the Codex runner in
both tmux and Tern. Both spellings of `NO_PROXY` exempt localhost, 127.0.0.1
and ::1. These settings are advisory. Tools can ignore or replace them, HTTPS
tunnels hide paths, and direct guest internet access remains possible. Docker
daemons and builds have separate environments. Container loopback normally
belongs to the container. No Docker proxy, host daemon, firewall or global
host defaults are configured.

GitHub uses the separate guest endpoint `127.0.0.1:3134`. The worker installs
wrappers in `/usr/local/bin` for interactive and noninteractive commands.
Git transport commands such as fetch, pull and push, and all gh commands,
exec the provisioned `ap git` or `ap gh` with stock tools first on PATH.
Before launching ap, the wrapper checks the configured address and the
socket inode recorded for the SSH listener. The client isolates its
environment and uses its own proxy, HTTPS-only Git transport, certificate,
cache and Git settings. Use HTTPS GitHub remotes.

Common local Git commands such as add, status, commit and worktree run
stock Git directly. This preserves an alternate index and keeps the CONNECT
password out of local hooks. These commands allow only file transport, so
implicit network fetches can fail. For local clones, pass an explicit path
such as `git clone ./source`. Other forms and unknown commands go through
ap, which drops most Git environment variables and ignores global and system
Git config. Do not depend on SSH remotes or an existing gh login. Absolute
paths, custom PATHs and other clients can bypass the wrappers. Keep Codex sign-in a [separate decision](security.md).

## Prepare the host

1. Review the operator policy and provision the desired modes with the
   managed Linux `ap init` and `ap start` workflow. Use peer `127.0.0.1`.
   Use the same account and executable that started the daemon. The default
   trusted binary is `~/.local/bin/ap`. To use another installation, set
   `MICROVM_AP` to its absolute canonical path in your host shell. No PATH
   search or build runs at worker startup. For GitHub use a Linux x86-64
   executable compatible with guest Ubuntu. A static build of `./cmd/ap`
   with `CGO_ENABLED=0` works. Keep this executable outside project checkouts.
2. The helper reads only selected files under
   `${XDG_CONFIG_HOME:-$HOME/.config}/agent-proxy/client`. Use the managed
   private directory and file permissions, with no symlinks. Address files
   contain exactly `127.0.0.1:PORT` without a newline. Host ports may differ
   from guest ports. HTTP reads `http.addr` and needs no guest files from the
   host. GitHub sends the client binary and only `github.addr` (rewritten for
   guest loopback), `github.pem` and `github.password` over SSH stdin. Client
   files live in private guest runtime storage under `/run`. The host YAML,
   operator directory, App key, installation tokens, control socket and SSH
   agent stay on the host.
3. Add the requested modes to the project profile. Omit either key to leave
   that capability off. Keep top-level login settings above table headings.

```toml
github_auth = false

[agent_proxy]
http = true
github = true
```

Proxy GitHub conflicts with `github_auth = true`. It requires stock Git and
gh in the base, sharing the same base definition as login transfer. HTTP
doesn't change the definition. No proxy configuration, wrappers, credentials
or forwards are installed during a base build. Use a fresh worker name for
any mode change, including migration from a worker that received a login.
Existing workers keep their saved profile. Retire old credentials separately.
HTTP alone does not disable the separate `github_auth` login transfer.
Keep managed files outside every source checkout. Ordinary snapshot and
Git history rules still apply to sources used for base builds and workers.

## Approve a named worker

Approve the exact name and modes in the host command environment each time
you use `setup`, `start`, `run`, `ssh` or `codex`. Use `api:http`, `api:github`
or `api:http,github` in that order. Never load this variable from project
files. Avoid a permanent export that could approve future reuse of a name.

```sh
microvm config
microvm base
MICROVM_AGENT_PROXY=api:http,github microvm run api
microvm status api
MICROVM_AGENT_PROXY=api:http,github microvm ssh api
microvm stop api
```

Approval opens a persistent SSH connection. Closing your terminal or unsetting
the variable leaves it running. Stop the worker to close it. Reconnect to check
the gateway, repair lost forwards and refresh client files. Restart existing
client processes after rotation. A compromised password needs rotation at
the gateway even after worker deletion.

## Health and recovery

The helper checks Linux /proc socket ownership against the managed ap process,
probes the selected services and checks the SSH server owns the guest listeners.
The GitHub check uses a local authenticated CONNECT and verifies the provisioned
TLS certificate. Health checks can generate denied or incomplete requests in
the audit log. They do not contact GitHub. `status` reports current gateway and
tunnel health without booting a VM. It does not verify the installed wrappers
or provider grants. Reuse requires the same worker SSH configuration and
pinned host keys. A lost control socket never allows a provisioning command
to open a fallback SSH session. These checks cannot guarantee subsequent
requests or continuously authenticate a port. Protect both loopback environments. Stop
workers before replacing or restarting a gateway, since another local process
could take a freed port and receive traffic or a CONNECT password.

- For an unavailable gateway, check `ap status`, the binary path, the selected
  XDG directory, file permissions, peer policy and certificate validity. Linux
  must permit inspecting your own processes and their sockets via /proc.
- For a forward failure, check the guest ports and SSH connectivity. A busy
  port is refused. Do not kill unrelated listeners or replace socket files.
  Retry the approved command after resolving the conflict. A custom base must
  leave `/usr/local/bin/git`, `/usr/local/bin/gh` and the managed profile script
  free and supply stock tools in `/usr/bin`.
- Without the gateway you can still use `list`, `status`, `stop`, `delete` and
  [collect](results.md). Collection uses local stock Git. A failed initial
  setup retains its disk. Restore the gateway and repeat the approved setup
  to finish before using `start`. Restore a missing saved profile from trusted
  state or use a new worker name. Never seal a proxy worker as a seed.

## Host smoke test

On a prepared Firecracker host, use a disposable trusted checkout and a
test gateway with minimal permissions. Use an unused name. With the profile
above, run `microvm base` and confirm `microvm setup smoke` refuses sharing.
Then run the following on the host.

```sh
MICROVM_AGENT_PROXY=smoke:http,github microvm setup smoke
microvm status smoke
MICROVM_AGENT_PROXY=smoke:http,github microvm ssh smoke
```

Expect healthy status. In the guest check the selected variables and tools.
The malformed proxy request should return 400 locally and appear in the HTTP
audit. These checks need no provider request.

```sh
test "$HTTPS_PROXY" = http://127.0.0.1:3128
test "$http_proxy" = "$HTTPS_PROXY"
curl -qsS --noproxy '*' -o /dev/null -w '%{http_code}\n' http://127.0.0.1:3128/
command -v git gh
git status --short
gh --version
exit
```

Repeat the approved SSH command, stop the worker, and run
`MICROVM_AGENT_PROXY=smoke:http,github microvm start smoke`. Check health
again. Stop and delete only this disposable worker when done. Verify the
host gateway remains running and unrelated workers are unaffected.
