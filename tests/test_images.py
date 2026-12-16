from pathlib import Path
import importlib.util
import json
import os
import tempfile
import unittest

from test_launcher import ROOT, shell


class ImageSafetyTests(unittest.TestCase):
    def test_interrupted_setup_resumes_only_its_recorded_image_definition(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            program = '''select_instance worker
select_base
mkdir -p "$state" "$image_pool/base-image"
start() { :; }
clone_image() { touch "$state/cloned"; }
copy_checkout() { :; }
run_hook() { return 23; }
setup'''
            first = shell(program, root)
            self.assertEqual(first.returncode, 23, first.stderr)
            worker = root / 'state/instances/worker'
            self.assertTrue((worker / 'image-definition.sha256').is_file())
            self.assertFalse((worker / 'ready').exists())
            retry = shell(program.replace('return 23', 'return 0')
                          .replace('touch "$state/cloned"', 'return 99'), root)
            self.assertEqual(retry.returncode, 0, retry.stderr)
            self.assertTrue((worker / 'ready').exists())
            self.assertEqual((worker / 'image-definition.sha256').read_text(),
                             (worker / 'dependencies.sha256').read_text())

    def test_partial_worker_cannot_be_relabelled_as_a_different_base(self):
        from test_launcher import profile
        spec = importlib.util.spec_from_file_location('config', ROOT / 'microvm_helper/config.py')
        config = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(config)
        for known_definition in (False, True):
            with self.subTest(known_definition=known_definition), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                worker = root / 'state/instances/partial'
                jail = worker / 'jailer/firecracker/partial/root'
                jail.mkdir(parents=True)
                disk = jail / 'rootfs.ext4'
                with disk.open('wb') as file:
                    file.truncate(40 * 1024 ** 3)
                for marker in ('image-prepared', 'provisioned', 'checkout-copied'):
                    (worker / marker).touch()
                if known_definition:
                    original = profile(root, vm=dict(cpus=2, memory_mib=4096, disk_gib=40))
                    (worker / 'image-definition.sha256').write_text(config.fingerprint(original) + '\n')
                result = shell('''select_instance partial
select_base
mkdir -p "$image_pool/base-image"
start() { :; }
run_hook() { :; }
setup''', root)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn('partially prepared', result.stderr)
                self.assertFalse((worker / 'ready').exists())
                self.assertFalse((worker / 'dependencies.sha256').exists())
                self.assertEqual(disk.stat().st_size, 40 * 1024 ** 3)

    def test_two_repositories_clone_one_base_into_independent_worker_disks(self):
        import subprocess
        spec = importlib.util.spec_from_file_location('config', ROOT / 'microvm_helper/config.py')
        config = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(config)
        cache = Path(os.environ.get('MICROVM_TEST_STORAGE', ROOT / '.local'))
        cache.mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(dir=cache) as directory:
            root = Path(directory)
            repos = [root / name for name in ('one', 'two')]
            for repo in repos:
                repo.mkdir()
                subprocess.run(['git', 'init', '-q', str(repo)], check=True)
            key = config.fingerprint(config.load(repos[0]))
            pool = root / 'state/bases' / key
            image = pool / 'base-images/image.fixture'
            image.mkdir(parents=True)
            (image / 'rootfs.ext4').write_bytes(b'base blocks\n' * 4096)
            for binary in ('vmlinux', 'firecracker', 'jailer'):
                (image / binary).write_text('fixture')
            (image / 'dependencies.sha256').write_text(key + '\n')
            (pool / 'base-image').symlink_to(image)
            for repo in repos:
                attempt = '''select_instance "$1"
mkdir -p "$state"
reserve_network
VM_CPUS=2 VM_MEMORY_MIB=4096
select_base
auth_status=$2
sudo() { [[ $1 == -v ]] || exit 98; return "$auth_status"; }
edit_image() { cp "$state/id_ed25519.pub" "$state/guest-host-key.pub"; }
clone_image'''
                worker = root / 'state/instances' / repo.name
                denied = shell(attempt, root, config.load(repo), repo.name, '23')
                self.assertEqual(denied.returncode, 23, denied.stderr)
                self.assertFalse((worker / 'id_ed25519').exists())
                self.assertFalse((worker / 'jailer').exists())
                result = shell(attempt, root, config.load(repo), repo.name, '0')
                if result.returncode and 'CoW clone failed' in result.stderr:
                    self.skipTest('filesystem has no reflinks; verified explicit clone refusal')
                self.assertEqual(result.returncode, 0, result.stderr)
            workers = [root / 'state/instances' / repo.name for repo in repos]
            self.assertNotEqual((workers[0] / 'id_ed25519.pub').read_bytes(),
                                (workers[1] / 'id_ed25519.pub').read_bytes())
            disks = [worker / 'jailer/firecracker' / repo.name / 'root/rootfs.ext4'
                     for worker, repo in zip(workers, repos)]
            original = (image / 'rootfs.ext4').read_bytes()
            with disks[0].open('r+b') as file:
                file.write(b'changed worker')
            self.assertEqual(disks[1].read_bytes(), original)
            self.assertEqual((image / 'rootfs.ext4').read_bytes(), original)

    def test_sanitization_removes_credentials_but_keeps_opt_dependencies(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            image = root / 'filesystem'
            for name in ('home/dev/.codex', 'root/.ssh', 'tmp', 'var/tmp', 'var/log',
                         'etc/ssh', 'var/lib/dbus', 'var/lib/systemd', 'opt/dependencies'):
                (image / name).mkdir(parents=True, exist_ok=True)
            for name in ('home/dev/.codex/auth.json', 'root/.ssh/key', 'tmp/token',
                         'var/log/secret', 'etc/ssh/ssh_host_ed25519_key', 'etc/machine-id',
                         'opt/dependencies/keep'):
                (image / name).write_text('fixture')
            result = shell('sudo() { "$@"; }; sanitize_image "$1"', root, None, str(image))
            self.assertEqual(result.returncode, 0, result.stderr)
            for name in ('home/dev', 'root/.ssh/key', 'tmp/token', 'var/log/secret',
                         'etc/ssh/ssh_host_ed25519_key'):
                self.assertFalse((image / name).exists(), name)
            self.assertEqual((image / 'etc/machine-id').read_text(), '')
            self.assertEqual((image / 'opt/dependencies/keep').read_text(), 'fixture')

    def test_guest_directory_symlink_cannot_delete_host_files(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            image, outside = root / 'filesystem', root / 'host'
            image.mkdir()
            outside.mkdir()
            (outside / 'keep').write_text('host data')
            (image / 'home').symlink_to(outside, target_is_directory=True)
            result = shell('sudo() { "$@"; }; sanitize_image "$1"', root, None, str(image))
            self.assertNotEqual(result.returncode, 0)
            self.assertEqual((outside / 'keep').read_text(), 'host data')

    def test_failed_base_sealing_preserves_previous_publication_and_seed(self):
        # Base/clone storage must support reflinks; exercise the checkout's filesystem.
        cache = Path(os.environ.get('MICROVM_TEST_STORAGE', ROOT / '.local'))
        cache.mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(dir=cache) as directory:
            root = Path(directory)
            state = root / 'state/instances/seed'
            jail = state / 'jailer/firecracker/seed/root'
            jail.mkdir(parents=True)
            (state / 'bin').mkdir()
            (state / 'ready').touch()
            (state / 'dependencies.sha256').write_text('fixture\n')
            for path in (jail / 'rootfs.ext4', jail / 'vmlinux', state / 'bin/firecracker', state / 'bin/jailer'):
                path.write_text('original seed')
            program = '''select_instance seed
start() { :; }
stop() { :; }
ssh_guest() { cat >/dev/null; }
run_hook() { :; }
dependency_fingerprint() { echo fixture; }
edit_image() { [[ ${SEAL_FAIL:-0} == 0 ]]; }
prepare_base
'''
            result = shell(program, root)
            if result.returncode and 'CoW copy failed' in result.stderr:
                self.assertFalse((root / 'state/bases/fixture/base-image').exists())
                self.skipTest('filesystem has no reflinks; verified explicit CoW refusal')
            self.assertEqual(result.returncode, 0, result.stderr)
            published = root / 'state/bases/fixture/base-image'
            generation = published.resolve()
            manifest = json.loads((generation / 'manifest.json').read_text())
            self.assertEqual(manifest['definition'], 'fixture')
            self.assertEqual(manifest['seed'], 'seed')
            result = shell('SEAL_FAIL=1\n' + program, root)
            self.assertNotEqual(result.returncode, 0)
            self.assertEqual(published.resolve(), generation)
            self.assertEqual((jail / 'rootfs.ext4').read_text(), 'original seed')


if __name__ == '__main__':
    unittest.main()
