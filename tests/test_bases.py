import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

from test_launcher import ROOT


class BaseInspectionTests(unittest.TestCase):
    def invoke(self, root, *args):
        return subprocess.run([str(ROOT / 'microvm'), *args], cwd=root,
                              env=dict(os.environ, MICROVM_STATE_DIR=str(root / 'state')),
                              text=True, capture_output=True, timeout=10)

    def test_empty_listing_needs_no_repository_and_creates_no_state(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            result = self.invoke(root, 'bases')
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn('No bases', result.stdout)
            self.assertFalse((root / 'state').exists())

    def test_listing_shows_current_retained_and_incomplete_generations(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            pool = root / 'state/bases' / ('a' * 64)
            for name in ('image.old', 'image.current', 'image.failed'):
                image = pool / 'base-images' / name
                image.mkdir(parents=True)
                if name != 'image.failed':
                    for artifact in ('rootfs.ext4', 'vmlinux', 'firecracker', 'jailer', 'dependencies.sha256'):
                        (image / artifact).write_text('fixture')
            (pool / 'base-image').symlink_to(pool / 'base-images/image.current')
            result = self.invoke(root, 'bases')
            self.assertEqual(result.returncode, 0, result.stderr)
            for value in ('image.old', 'image.current', 'image.failed', 'current', 'retained', 'incomplete', 'unknown'):
                self.assertIn(value, result.stdout)
            self.assertNotIn('\t', result.stdout)
            lines = result.stdout.splitlines()
            for row in lines[1:]:
                self.assertTrue(row.startswith('a' * 12 + '  '))
                for heading, value in zip(('GENERATION', 'STATUS', 'CREATED', 'REPOS'), row.split()[1:5]):
                    self.assertEqual(row.index(value, lines[0].index(heading)), lines[0].index(heading))
            self.assertIn('KiB', result.stdout)
            self.assertFalse((root / 'state/instances').exists())

    def test_listing_shows_known_repositories_instead_of_seed_names(self):
        from test_launcher import profile
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            old_key, new_key = 'a' * 64, 'b' * 64
            for key in (old_key, new_key):
                image = root / 'state/bases' / key / 'base-images/image.fixture'
                image.mkdir(parents=True)
                for artifact in ('rootfs.ext4', 'vmlinux', 'firecracker', 'jailer', 'dependencies.sha256'):
                    (image / artifact).write_text('fixture')
                if key == new_key:
                    (image / 'manifest.json').write_text(json.dumps({
                        'imported_from': str(root / 'state/bases' / old_key / 'base-images/image.old')}))
            for name, repo in (('one', '/moved/almanac'), ('two', '/other/api'), ('duplicate', '/moved/almanac')):
                worker = root / 'state/instances' / name
                worker.mkdir(parents=True)
                (worker / 'profile.json').write_text(json.dumps(profile(repo)))
                (worker / 'image-definition.sha256').write_text(old_key + '\n')
            broken = root / 'state/instances/broken'
            broken.mkdir()
            (broken / 'profile.json').write_text('{')
            result = self.invoke(root, 'bases')
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn('REPOS', result.stdout.splitlines()[0])
            self.assertNotIn('SEED', result.stdout.splitlines()[0])
            for row in result.stdout.splitlines()[1:]:
                self.assertIn('almanac,api', row)

    def test_corrupt_manifest_does_not_hide_other_generations(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            pool = root / 'state/bases' / ('a' * 64)
            for name in ('image.good', 'image.corrupt'):
                image = pool / 'base-images' / name
                image.mkdir(parents=True)
                for artifact in ('rootfs.ext4', 'vmlinux', 'firecracker', 'jailer', 'dependencies.sha256'):
                    (image / artifact).write_text('fixture')
            for content in ('', '[]'):
                (pool / 'base-images/image.corrupt/manifest.json').write_text(content)
                result = self.invoke(root, 'bases')
                self.assertEqual(result.returncode, 0, result.stderr)
                rows = [line.split() for line in result.stdout.splitlines()[1:]]
                self.assertIn(['image.corrupt', 'incomplete'], [row[1:3] for row in rows])
                self.assertIn(['image.good', 'retained'], [row[1:3] for row in rows])

    def test_info_selects_repository_definition_and_supports_old_bases(self):
        from microvm_helper import config
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            repo = root / 'repo'
            repo.mkdir()
            subprocess.run(['git', 'init', '-q', str(repo)], check=True)
            key = config.fingerprint(config.load(repo))
            image = root / 'state/bases' / key / 'base-images/image.old'
            image.mkdir(parents=True)
            for artifact in ('rootfs.ext4', 'vmlinux', 'firecracker', 'jailer', 'dependencies.sha256'):
                (image / artifact).write_text('fixture')
            (image.parent.parent / 'base-image').symlink_to(image)
            result = self.invoke(root, 'base', 'info', '--repo', str(repo))
            self.assertEqual(result.returncode, 0, result.stderr)
            data = json.loads(result.stdout)
            self.assertEqual(data['definition'], key)
            self.assertEqual(data['generation'], 'image.old')
            self.assertIsNone(data['created_at'])
            self.assertGreater(data['allocated_bytes'], 0)
            self.assertFalse((root / 'state/instances').exists())
            (image.parent.parent / 'base-image').unlink()
            missing = self.invoke(root, 'base', 'info', '--repo', str(repo))
            self.assertNotEqual(missing.returncode, 0)
            self.assertIn('No prepared base', missing.stderr)

    def test_manifest_records_build_metadata_without_host_credentials(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'rootfs.ext4').write_bytes(b'fixture')
            profile = dict(packages=['make'], docker=True, codex=False, tern=False,
                           github_auth=True, codex_auth=True, repo='/private/repo')
            result = subprocess.run(['python3', str(ROOT / 'microvm_helper/bases.py'),
                                     'record', str(root), 'definition', 'seed-one'],
                                    env=dict(os.environ, MICROVM_PROFILE=json.dumps(profile)),
                                    capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            data = json.loads((root / 'manifest.json').read_text())
            self.assertEqual(data['seed'], 'seed-one')
            self.assertEqual(data['packages'], ['make'])
            self.assertEqual(data['tools'], ['docker', 'github_cli'])
            self.assertEqual(data['disk_bytes'], 7)
            self.assertTrue(data['created_at'].endswith('+00:00'))
            self.assertNotIn('/private/repo', json.dumps(data))
            self.assertNotIn('codex_auth', data)
            self.assertEqual(data['repo'], 'repo')

    def test_inspection_rejects_build_options(self):
        with tempfile.TemporaryDirectory() as directory:
            for args in (('bases', '--rebuild'), ('bases', 'worker'),
                         ('bases', '--repo', directory), ('base', 'info', '--rebuild')):
                result = self.invoke(Path(directory), *args)
                self.assertNotEqual(result.returncode, 0)
                self.assertFalse((Path(directory) / 'state').exists())
