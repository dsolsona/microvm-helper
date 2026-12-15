import json
import os
from pathlib import Path
import shlex
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


def profile(directory, **overrides):
    result = dict(repo=str(directory), packages=[], dependencies=[],
                  repositories={}, hooks={}, vm=dict(cpus=2, memory_mib=4096, disk_gib=20),
                  docker=False, codex=False, tern=False, github_auth=False, codex_auth=False)
    result.update(overrides)
    return result


def shell(program, directory, settings=None, *args):
    return subprocess.run(['bash', '-c', 'source "$1"\nshift\n' + program,
                           'test', str(ROOT / 'microvm_helper/launcher.sh'), *args],
                          env=dict(os.environ, MICROVM_STATE_DIR=str(directory / 'state'),
                                   MICROVM_PROFILE=json.dumps(settings or profile(directory))),
                          capture_output=True, text=True, timeout=15)


class LauncherTests(unittest.TestCase):
    def test_codex_login_copy_preserves_existing_credentials_and_aborts_on_ssh_errors(self):
        for probe_status in (255, 0, 1):
            with self.subTest(probe_status=probe_status), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                (root / 'host').mkdir()
                (root / 'host/auth.json').write_text('host-token')
                guest = root / 'guest/.codex'
                guest.mkdir(parents=True)
                if probe_status != 1:
                    (guest / 'auth.json').write_text('refreshed-guest-token')
                result = shell('''select_instance worker
select_base() { image_pool=$base/bases/fixture; }
dependency_fingerprint() { echo fixture; }
mkdir -p "$state" "$base/bases/fixture/base-image"
printf 'fixture\\n' > "$state/image-definition.sha256"
touch "$state/image-prepared" "$state/provisioned" "$state/checkout-copied"
CODEX_HOME=$repo/host
probe_status=$1
start() { :; }
configure_guest_codex() { :; }
ssh_guest() {
    if [[ $* == 'dev test -s /home/dev/.codex/auth.json' ]]; then
        return "$probe_status"
    elif [[ $* == *'cat > /home/dev/.codex/auth.json'* ]]; then
        local command=${2//\\/home\\/dev/$repo/guest}
        bash -c "$command"
    fi
    return 0
}
setup
''', root, profile(root, codex=True, codex_auth=True), str(probe_status))
                self.assertEqual((guest / 'auth.json').read_text(),
                                 'host-token' if probe_status == 1 else 'refreshed-guest-token')
                ready = root / 'state/instances/worker/ready'
                if probe_status == 255:
                    self.assertNotEqual(result.returncode, 0)
                    self.assertFalse(ready.exists())
                else:
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertTrue(ready.exists())

    def test_guest_session_probe_uses_guest_python_without_host_environment(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / '.codex').mkdir()
            (root / '.codex/microvm-terminal-tern').touch()
            result = shell(r'''ssh_guest() {
    [[ $2 == 'if test '* ]] || return 98
    local command=${2//\/home\/dev/$repo}
    env -u python bash -uc 'python3() { return 0; }; eval "$1"' test "$command"
}
launch_agent''', root)
            self.assertEqual(result.returncode, 0, result.stderr)

    def test_hooks_are_streamed_to_the_guest_without_host_execution(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / '.microvm.d').mkdir()
            sentinel = root / 'host-execution'
            program = f'touch {sentinel}\n'
            (root / '.microvm.d/base.sh').write_text(program)
            result = shell('ssh_guest() { cat; }; run_hook base', root,
                           profile(root, hooks={'base': 'base.sh'}))
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout, program)
            self.assertFalse(sentinel.exists())

    def test_hook_commands_cannot_consume_the_remaining_script_from_stdin(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / '.microvm.d').mkdir()
            for padding in ('', '#' + 'x' * 140000 + '\n'):
                with self.subTest(large=bool(padding)):
                    (root / '.microvm.d/base.sh').write_text(padding + 'cat >/dev/null\nprintf "hook completed\\n"\n')
                    result = shell(r'''ssh_guest() {
    local command=${2//\/home\/dev\/workspace\/.worktrees\/codex/$repo}
    bash -c "$command"
}
run_hook base''', root, profile(root, hooks={'base': 'base.sh'}))
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertEqual(result.stdout, 'hook completed\n')

    def test_readonly_lifecycle_needs_no_repo_no_optional_runtime_and_no_state_writes(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for action in ('list', 'status'):
                args = [] if action == 'list' else ['absent']
                result = subprocess.run([str(ROOT / 'microvm'), action, *args], cwd=root,
                                        env=dict(os.environ, MICROVM_STATE_DIR=str(root / 'state')),
                                        capture_output=True, text=True)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertFalse((root / 'state').exists())

    def test_names_share_one_allocator_and_never_use_almanac_network(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            result = shell('''mkdir -p "$base"
for worker in one two; do
    select_instance "$worker"
    mkdir -p "$state"
    reserve_network
    printf '%s %s %s\n' "$name" "$guest" "$tap"
done''', root)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout.splitlines(), ['one 192.168.224.6 mvfc1', 'two 192.168.224.10 mvfc2'])

    def test_plain_run_uses_shell_without_codex_tern_or_login_transfer(self):
        for args in (('plain',), ()):
            with self.subTest(args=args), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                (root / 'state/bases/fixture/base-image').mkdir(parents=True)
                result = shell('''dependency_fingerprint() { echo fixture; }
check() { echo 'Host prerequisites passed'; }
setup() { echo setup; }
start() { echo start; }
check_local_tern() { echo unexpected-tern; exit 99; }
launch_agent() { echo unexpected-agent; exit 99; }
ssh_guest() { printf '%s\n' "$*"; }
main run "$@"''', root, None, *args)
                self.assertEqual(result.returncode, 0, result.stderr)
                worker, = (root / 'state/instances').iterdir()
                name = worker.name
                self.assertIn(f'Worker: {name}', result.stdout)
                self.assertIn(f'Worker {name} is running.', result.stdout)
                self.assertIn(f'microvm ssh {name}', result.stdout)
                self.assertIn(f'microvm stop {name}', result.stdout)
                self.assertLess(result.stdout.index(f'Worker: {name}'), result.stdout.index('setup'))
                self.assertLess(result.stdout.index('is running.'), result.stdout.index('-t dev'))
                self.assertNotIn('Host prerequisites', result.stdout)
                self.assertIn('/home/dev/workspace/.worktrees/codex', result.stdout)

    def test_codex_run_without_prompt_opens_interactively_on_both_backends(self):
        for tern in (False, True):
            with self.subTest(tern=tern), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                (root / 'state/bases/fixture/base-image').mkdir(parents=True)
                result = shell('''dependency_fingerprint() { echo fixture; }
check() { :; }
setup() { :; }
start() { :; }
check_local_tern() { :; }
check_legacy_agent() { :; }
prepare_tern() { :; }
restore_tern_agent() { :; }
ssh_guest() {
    if [[ $2 == 'if test '* ]]; then return 1; fi
    if [[ $* == 'dev bash -s' ]]; then cat >/dev/null
    elif [[ $2 != *'touch /home/dev/.codex/microvm-prompt.used'* ]]; then
        echo 'unexpected prompt write' >&2; return 99
    fi
}
attach_tmux() { echo tmux; }
connect_tern() { echo tern; }
main run interactive''', root, profile(root, codex=True, tern=tern))
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn('Worker interactive is running.', result.stdout)
                self.assertIn('microvm codex interactive', result.stdout)
                self.assertEqual(result.stdout.splitlines()[-1], 'tern' if tern else 'tmux')

    def test_codex_runner_resumes_after_restart_without_replaying_prompts(self):
        for tern in (False, True):
            for scenario in ('restart', 'prompt', 'live', 'live-prompt', 'unknown', 'restored', 'restored-prompt'):
                if scenario.startswith('restored') and not tern:
                    continue
                with self.subTest(tern=tern, scenario=scenario), tempfile.TemporaryDirectory() as directory:
                    root = Path(directory)
                    guest = root / 'guest/.codex'
                    guest.mkdir(parents=True)
                    # Existing workers can have a runner written by an older helper.
                    runner = guest / 'microvm-run'
                    runner.write_text('#!/bin/sh\nexit 91\n')
                    runner.chmod(0o700)
                    task = f'Check "quoted text"\nand literal $(touch "{root}/unexpected")'
                    (guest / 'microvm-prompt.txt').write_text(task)
                    if tern:
                        (guest / 'microvm-terminal-tern').touch()
                    tools = root / 'tools'
                    tools.mkdir()
                    codex = tools / 'codex'
                    codex.write_text('#!/bin/sh\nprintf "%s\\0" "$@" >> "$CODEX_ARGS"\n')
                    codex.chmod(0o700)
                    result = shell(r'''export PATH="$repo/tools:$PATH" CODEX_ARGS="$repo/args"
export GUEST_RUNNER="$repo/guest/.codex/microvm-run"
scenario=$1
if [[ $scenario == *prompt ]]; then prompt=$2; fi
if [[ $scenario == live* ]]; then touch "$repo/live"; fi
restore_tern_agent() {
    if [[ $scenario == restored* ]]; then
        touch "$repo/guest/.codex/microvm-prompt.used"
        touch "$repo/restored"
    fi
}
ssh_guest() {
    if [[ $2 == 'if test '* ]]; then
        if [[ $scenario == unknown ]]; then return 255; fi
        [[ -f $repo/live || ( $scenario == restored* && ! -f $repo/restored ) ]]
        return
    fi
    local program
    if [[ $* == 'dev bash -s' ]]; then program=$(cat); else program=$2; fi
    program=${program//\/home\/dev/$repo/guest}
    bash -c 'tmux() { "${@: -1}"; }; python3() { "$GUEST_RUNNER"; }; eval "$1"' test "$program"
}
launch_agent
# A second launch after the first process exits must resume without its old task.
if [[ $scenario == prompt || $scenario == restored-prompt ]]; then "$GUEST_RUNNER"; fi
''', root, profile(root, codex=True, tern=tern), scenario, task)
                    if scenario in ('unknown', 'live-prompt'):
                        self.assertNotEqual(result.returncode, 0)
                        self.assertIn('could not inspect Codex session' if scenario == 'unknown'
                                      else 'Codex session already exists', result.stderr)
                    else:
                        self.assertEqual(result.returncode, 0, result.stderr)
                    if scenario in ('live', 'live-prompt', 'unknown'):
                        self.assertFalse((root / 'args').exists())
                        self.assertFalse((guest / 'microvm-prompt.used').exists())
                    else:
                        args = (root / 'args').read_text().split('\0')[:-1]
                        options = ['--sandbox', 'danger-full-access', '--ask-for-approval', 'never',
                                   '-c', f'projects."{root}/guest/workspace".trust_level="trusted"']
                        expected = options + ['resume', '--last']
                        if scenario in ('prompt', 'restored-prompt'):
                            expected = options + ['--', task] + expected
                        self.assertEqual(args, expected)
                        self.assertTrue((guest / 'microvm-prompt.used').exists())
                    self.assertEqual((guest / 'microvm-prompt.txt').read_text(), task)
                    self.assertFalse((root / 'unexpected').exists())

    def test_explicit_empty_prompts_and_prompts_without_codex_are_still_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for value, codex, message in (('', True, 'prompt must not be empty'),
                                          ('  ', True, 'prompt must not be empty'),
                                          ('task', False, '--prompt requires codex = true')):
                with self.subTest(value=value, codex=codex):
                    result = shell('main run worker --prompt "$1"', root,
                                   profile(root, codex=codex), value)
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn(message, result.stderr)
                    self.assertFalse((root / 'state').exists())

    def test_missing_base_fails_without_reserving_name_or_network(self):
        with tempfile.TemporaryDirectory(prefix='microvm missing base ') as directory:
            root = Path(directory)
            for args in (('run',), ('run', 'worker'), ('setup', 'worker')):
                with self.subTest(args=args):
                    result = shell('check() { echo unexpected-check >&2; exit 99; }; main "$@"',
                                   root, None, *args)
                    self.assertNotEqual(result.returncode, 0)
                    self.assertEqual(result.stdout, '')
                    self.assertIn('No VM was created or started', result.stderr)
                    self.assertIn('microvm base', result.stderr)
                    command = result.stderr.split('Run: ', 1)[1].strip()
                    self.assertEqual(shlex.split(command), ['microvm', 'base', '--repo', str(root)])
                    self.assertNotIn('PATH', result.stderr)
                    self.assertNotIn('unexpected-check', result.stderr)
                    self.assertFalse((root / 'state').exists())

    def test_missing_base_preserves_existing_partial_worker(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            worker = root / 'state/instances/partial'
            worker.mkdir(parents=True)
            disk = worker / 'disk'
            disk.write_text('existing partial disk')
            result = shell('check() { exit 99; }; main run partial', root)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn('Worker partial was left unchanged', result.stderr)
            self.assertIn('microvm status partial', result.stderr)
            self.assertEqual(disk.read_text(), 'existing partial disk')
            self.assertEqual(list(worker.iterdir()), [disk])

    def test_failed_setup_reports_worker_name_without_claiming_it_is_running(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'state/bases/fixture/base-image').mkdir(parents=True)
            result = shell('''dependency_fingerprint() { echo fixture; }
check() { :; }
setup() { echo 'guest setup failed' >&2; return 42; }
main run broken''', root)
            self.assertEqual(result.returncode, 42, result.stderr)
            self.assertIn('Worker: broken', result.stdout)
            self.assertIn('guest setup failed', result.stderr)
            self.assertIn('microvm status broken', result.stderr)
            self.assertNotIn('is running.', result.stdout)
            self.assertTrue((root / 'state/instances/broken/profile.json').exists())

    def test_named_delete_is_required_and_unsafe_names_are_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for args in (['delete'], ['status', '../escape'], ['status', 'a;touch'], ['status', 'X']):
                result = shell('main "$@"', root, None, *args)
                self.assertNotEqual(result.returncode, 0)
                self.assertFalse((root / 'state').exists())

    def test_existing_worker_uses_saved_tool_profile(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            worker = root / 'state/instances/native'
            worker.mkdir(parents=True)
            (worker / 'profile.json').write_text(json.dumps(profile(
                root, codex=True, tern=True, project_id='legacy-repo',
                vm=dict(cpus=2, memory_mib=4096, disk_gib=80))))
            (worker / 'ready').touch()
            result = shell('''check() { :; }
dependency_fingerprint() { echo 'unexpected source lookup' >&2; return 99; }
check_local_tern() { echo preflight; }
check_legacy_agent() { :; }
start() { echo start; }
prepare_tern() { echo prepare; }
restore_tern_agent() { echo restore; }
launch_agent() { echo launch; }
connect_tern() { echo connect; }
main codex native''', root)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout.splitlines(), ['preflight', 'start', 'prepare', 'launch', 'connect'])


if __name__ == '__main__':
    unittest.main()
