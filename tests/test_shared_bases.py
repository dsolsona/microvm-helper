import importlib.util
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

from test_launcher import ROOT


class SharedBaseTests(unittest.TestCase):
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
