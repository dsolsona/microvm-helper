import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

from test_launcher import ROOT, profile, shell


class WorkerListingTests(unittest.TestCase):
    def invoke(self, root, *args):
        return subprocess.run([str(ROOT / 'microvm'), 'list', *args], cwd=root,
                              env=dict(os.environ, MICROVM_STATE_DIR=str(root / 'state'),
                                       VM_CPUS='31', VM_MEMORY_MIB='65536'),
                              text=True, capture_output=True, timeout=10)

    def test_default_lists_saved_repository_actual_resources_and_terminal(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for name, options in (('shell-worker', {}), ('tmux-worker', {'codex': True}),
                                  ('tern-worker', {'codex': True, 'tern': True})):
                state = root / 'state/instances' / name
                jail = state / 'jailer/firecracker' / name / 'root'
                jail.mkdir(parents=True)
                (state / 'profile.json').write_text(json.dumps(profile('/moved/my-project', **options)))
                (state / 'ready').touch()
                (state / 'network-slot').write_text('1\n')
                (jail / 'vm.json').write_text(json.dumps({'machine-config': {'vcpu_count': 4, 'mem_size_mib': 8192}}))
            result = self.invoke(root)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertNotIn('\t', result.stdout)
            self.assertEqual(result.stdout.splitlines()[0].split(),
                             ['NAME', 'STATE', 'IP', 'REPO', 'CPU', 'RAM', 'TERMINAL'])
            for terminal in ('shell', 'codex/tmux', 'codex/tern'):
                self.assertIn(terminal, result.stdout)
            for row in result.stdout.splitlines()[1:]:
                self.assertIn('my-project', row)
                self.assertIn('8.0 GiB', row)
                self.assertEqual(row.split()[4], '4')
            self.assertNotIn('/moved/', result.stdout)
            self.assertFalse((root / 'state/instances/shell-worker/created-at').exists())

    def test_long_listing_reports_progress_disk_base_and_timestamps(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            state = root / 'state/instances/partial'
            jail = state / 'jailer/firecracker/partial/root'
            jail.mkdir(parents=True)
            (state / 'profile.json').write_text(json.dumps(profile('/moved/my-project')))
            (state / 'image-prepared').touch()
            (state / 'image-definition.sha256').write_text('a' * 64 + '\n')
            (state / 'created-at').write_text('2026-11-18T12:00:00Z\n')
            (state / 'last-started-at').write_text('2026-11-18T12:05:00Z\n')
            (jail / 'rootfs.ext4').write_bytes(b'fixture')
            result = self.invoke(root, '--long')
            self.assertEqual(result.returncode, 0, result.stderr)
            for value in ('partial', 'provisioning', 'aaaaaaaaaaaa', '/moved/my-project',
                          '2026-11-18 12:00:00', '2026-11-18 12:05:00', 'KiB'):
                self.assertIn(value, result.stdout)

    def test_missing_or_corrupt_worker_metadata_is_unknown(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for name, content in (('missing', None), ('corrupt', '{'), ('wrong-type', '[]'),
                                  ('invalid-fields', '{"codex": "false", "tern": "false"}')):
                state = root / 'state/instances' / name
                state.mkdir(parents=True)
                if content is not None:
                    (state / 'profile.json').write_text(content)
                jail = state / 'jailer/firecracker' / name / 'root'
                jail.mkdir(parents=True)
                (jail / 'vm.json').write_text(json.dumps({'machine-config': {
                    'vcpu_count': None, 'mem_size_mib': 10**310 if name == 'invalid-fields' else []}}))
                (state / 'ready').touch()
            result = self.invoke(root, '--long')
            self.assertEqual(result.returncode, 0, result.stderr)
            for value in ('missing', 'corrupt', 'wrong-type', 'unknown', 'stopped'):
                self.assertIn(value, result.stdout)
            for row in result.stdout.splitlines()[1:]:
                self.assertEqual(row.split()[4:6], ['unknown', 'unknown'])
                self.assertEqual(row.split()[6], 'unknown')

    def test_long_is_only_a_list_option_and_rejects_duplicates(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for args in (('list', '--long', '--long'), ('list', 'worker'),
                         ('list', '--prompt', 'text'), ('list', '--repo', directory),
                         ('bases', '--long'), ('run', '--long')):
                result = subprocess.run([str(ROOT / 'microvm'), *args], cwd=root,
                                        env=dict(os.environ, MICROVM_STATE_DIR=str(root / 'state')),
                                        capture_output=True, text=True)
                self.assertNotEqual(result.returncode, 0, args)
                self.assertFalse((root / 'state').exists())

    def test_start_timestamp_changes_only_when_a_vm_is_launched(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            result = shell('''select_instance worker
mkdir -p "$jail"
touch "$jail/vm.json"
running() { [[ -f $state/started ]]; }
network_down() { :; }
network_up() { :; }
sudo() { if [[ $1 == "$state/bin/jailer" ]]; then touch "$state/started"; fi; }
ssh_guest() { :; }
start
cat "$state/last-started-at"
printf 'preserved\\n' > "$state/last-started-at"
start
cat "$state/last-started-at"
''', root)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertRegex(result.stdout, r'\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ')
            self.assertTrue(result.stdout.endswith('preserved\n'))

    def test_creation_timestamp_is_preserved_when_retrying_preparation(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'state/bases/fixture/base-image').mkdir(parents=True)
            program = '''dependency_fingerprint() { echo fixture; }
check() { :; }
setup() { return 42; }
main setup worker'''
            result = shell(program, root)
            self.assertEqual(result.returncode, 42, result.stderr)
            created = root / 'state/instances/worker/created-at'
            self.assertRegex(created.read_text(), r'^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ\n$')
            created.write_text('preserved\n')
            result = shell(program, root)
            self.assertEqual(result.returncode, 42, result.stderr)
            self.assertEqual(created.read_text(), 'preserved\n')
