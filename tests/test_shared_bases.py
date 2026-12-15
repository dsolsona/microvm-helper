import importlib.util
import fcntl
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

from test_launcher import ROOT


class SharedBaseTests(unittest.TestCase):
    def test_legacy_adoption_waits_for_an_existing_adoption(self):
        cache = ROOT / '.local'
        cache.mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(dir=cache) as directory:
            root = Path(directory)
            source, pool = root / 'source', root / 'pool'
            source.mkdir()
            pool.mkdir()
            for name in ('rootfs.ext4', 'vmlinux', 'firecracker', 'jailer'):
                (source / name).write_text('sealed base')
            with (pool / 'base-image.lock').open('w') as lock:
                fcntl.flock(lock, fcntl.LOCK_EX)
                with subprocess.Popen(['python3', str(ROOT / 'microvm_helper/bases.py'),
                                       'migrate', str(pool), str(source), 'definition'],
                                      stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True) as child:
                    try:
                        with self.assertRaises(subprocess.TimeoutExpired):
                            child.communicate(timeout=0.2)
                    finally:
                        fcntl.flock(lock, fcntl.LOCK_UN)
                    output, error = child.communicate(timeout=10)
                    if child.returncode and 'reflink' in error:
                        self.skipTest('filesystem has no reflinks')
                    self.assertEqual(child.returncode, 0, error)
                    self.assertTrue((pool / 'base-image/rootfs.ext4').is_file(), output)

    def test_another_repo_reuses_the_base_without_allocating_a_seed(self):
        spec = importlib.util.spec_from_file_location('config', ROOT / 'microvm_helper/config.py')
        config = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(config)
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            one, two = root / 'one', root / 'two'
            for repo in (one, two):
                repo.mkdir()
                subprocess.run(['git', 'init', '-q', str(repo)], check=True)
            key = config.fingerprint(config.load(one))
            pool = root / 'state/bases' / key
            image = pool / 'base-images/image.fixture'
            image.mkdir(parents=True)
            for name in ('rootfs.ext4', 'vmlinux', 'firecracker', 'jailer'):
                (image / name).write_text('fixture')
            (image / 'dependencies.sha256').write_text(key + '\n')
            (pool / 'base-image').symlink_to(image)
            env = dict(os.environ, MICROVM_STATE_DIR=str(root / 'state'))
            result = subprocess.run([str(ROOT / 'microvm'), 'base'], cwd=two, env=env,
                                    text=True, capture_output=True, timeout=10)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn('Reusing prepared base', result.stdout)
            self.assertIn(key, result.stdout)
            self.assertFalse((root / 'state/instances').exists())
            self.assertEqual((image / 'rootfs.ext4').read_text(), 'fixture')
            (image / 'dependencies.sha256').write_text('wrong-definition\n')
            invalid = subprocess.run([str(ROOT / 'microvm'), 'base'], cwd=two, env=env,
                                     text=True, capture_output=True, timeout=10)
            self.assertNotEqual(invalid.returncode, 0)
            self.assertIn('fingerprint is invalid', invalid.stderr)
            self.assertFalse((root / 'state/instances').exists())
            (image / 'dependencies.sha256').write_text(key + '\n')
            # An explicit rebuild must enter preparation, rather than returning the cache hit.
            tools = root / 'tools'
            tools.mkdir()
            (tools / 'uname').write_text('#!/bin/sh\necho Unsupported\n')
            (tools / 'uname').chmod(0o700)
            env['PATH'] = str(tools) + os.pathsep + env['PATH']
            result = subprocess.run([str(ROOT / 'microvm'), 'base', '--rebuild'], cwd=two, env=env,
                                    text=True, capture_output=True, timeout=10)
            self.assertNotEqual(result.returncode, 0)
            self.assertNotIn('Reusing prepared base', result.stdout)
            self.assertIn('Linux', result.stderr)
            self.assertNotIn('Host prerequisites', result.stdout)
            self.assertFalse((root / 'state/instances').exists())

    def test_existing_base_is_reused_after_repository_inputs_change(self):
        from test_launcher import shell
        from microvm_helper import config
        cache = ROOT / '.local'
        cache.mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(dir=cache) as directory:
            root = Path(directory)
            repo = root / 'repo'
            subprocess.run(['git', 'init', '-q', str(repo)], check=True)
            (repo / '.microvm.d').mkdir()
            (repo / '.microvm.d/config.toml').write_text('dependencies = ["Makefile"]\n')
            (repo / 'Makefile').write_text('changed test target\n')
            profile = config.load(repo)
            old_key = 'a' * 64
            pool = root / 'state/bases' / old_key
            image = pool / 'base-images/image.old'
            image.mkdir(parents=True)
            for artifact in ('rootfs.ext4', 'vmlinux', 'firecracker', 'jailer'):
                (image / artifact).write_bytes(b'original base')
            with (image / 'rootfs.ext4').open('r+b') as disk:
                disk.truncate(20 * 1024**3)
            (image / 'dependencies.sha256').write_text(old_key + '\n')
            (pool / 'base-image').symlink_to(image)
            worker = root / 'state/instances/existing'
            worker.mkdir(parents=True)
            (worker / 'profile.json').write_text(json.dumps(profile))
            (worker / 'image-definition.sha256').write_text(old_key + '\n')
            result = shell('select_base\nreuse_base', root, profile)
            if result.returncode and 'reflink' in result.stderr:
                self.skipTest('filesystem has no reflinks')
            self.assertEqual(result.returncode, 0, result.stderr)
            new_pool = root / 'state/bases' / config.fingerprint(profile)
            self.assertTrue((new_pool / 'base-image/rootfs.ext4').is_file())
            self.assertEqual((image / 'dependencies.sha256').read_text(), old_key + '\n')
            self.assertEqual(sorted(path.name for path in (root / 'state/instances').iterdir()), ['existing'])
            # The run command reaches host preflight rather than rejecting this base.
            run = shell('check() { return 77; }; main run new-worker', root, profile)
            self.assertEqual(run.returncode, 77, run.stderr)
            self.assertNotIn('No matching dependency base', run.stderr)
            # A later edit and deleting the worker cannot invalidate the migrated base.
            (repo / 'Makefile').write_text('another unrelated edit\n')
            (worker / 'profile.json').unlink()
            retry = shell('select_base\nreuse_base', root, config.load(repo))
            self.assertEqual(retry.returncode, 0, retry.stderr)
            changed = dict(profile, packages=['make'])
            mismatch = shell('select_base\nreuse_base', root, changed)
            self.assertNotEqual(mismatch.returncode, 0)
