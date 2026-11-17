import json
import os
from pathlib import Path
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
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'state/bases/fixture/base-image').mkdir(parents=True)
            result = shell('''dependency_fingerprint() { echo fixture; }
check() { :; }
setup() { echo setup; }
start() { echo start; }
check_local_tern() { echo unexpected-tern; exit 99; }
launch_agent() { echo unexpected-agent; exit 99; }
ssh_guest() { printf '%s\n' "$*"; }
main run plain''', root)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout.splitlines()[:2], ['setup', 'start'])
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
                self.assertEqual(result.stdout.strip(), 'tern' if tern else 'tmux')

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
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            result = shell('check() { :; }; main setup worker', root)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn('base', result.stderr)
            self.assertFalse((root / 'state').exists())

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
            self.assertEqual(result.stdout.splitlines(), ['preflight', 'start', 'prepare', 'restore', 'launch', 'connect'])


if __name__ == '__main__':
    unittest.main()
