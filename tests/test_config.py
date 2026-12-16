import importlib.util
import os
import json
from pathlib import Path
import subprocess
import shutil
import tempfile
import tomllib
import unittest

ROOT = Path(__file__).resolve().parents[1]


class ConfigurationTests(unittest.TestCase):
    def setUp(self):
        spec = importlib.util.spec_from_file_location('config', ROOT / 'microvm_helper/config.py')
        self.config = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.config)

    def test_profiles_validate_before_any_vm_side_effect(self):
        invalid = ('agent_proxy = true', '[agent_proxy]\nhttp = 1', '[agent_proxy]\ngithub = "yes"',
                   '[agent_proxy]\npath = "/tmp"', 'github_auth = true\n[agent_proxy]\ngithub = true',
                   'typo = true', 'codex = "yes"', 'packages = ["--allow-unauthenticated"]',
                   'packages = ["git; touch /tmp/no"]', 'dependencies = ["../outside"]',
                   'tern = true', '[vm]\ncpus = true', '[vm]\ncpus = 0',
                   '[hooks]\nbase = "../../outside"', '[hooks]\nhost = "base.sh"')
        with tempfile.TemporaryDirectory() as directory:
            repo = Path(directory)
            subprocess.run(['git', 'init', '-q', str(repo)], check=True)
            (repo / '.microvm.d').mkdir()
            for text in invalid:
                (repo / '.microvm.d/config.toml').write_text(text)
                with self.subTest(text=text), self.assertRaises(ValueError):
                    self.config.load(repo)

    def test_proxy_base_identity_tracks_only_installed_tools(self):
        with tempfile.TemporaryDirectory() as directory:
            repo = Path(directory)
            subprocess.run(['git', 'init', '-q', str(repo)], check=True)
            (repo / '.microvm.d').mkdir()
            plain = self.config.load(repo)
            self.assertEqual(plain.pop('agent_proxy'), dict(http=False, github=False))
            key = self.config.fingerprint
            self.assertEqual(key(plain), key(dict(plain, agent_proxy=dict(http=True))))
            github = dict(plain, agent_proxy=dict(github=True))
            self.assertNotEqual(key(plain), key(github))
            self.assertEqual(key(dict(plain, github_auth=True)), key(github))
            self.assertIn('proxy_github=0', self.config.shell(plain))

    def test_base_identity_survives_dependency_hook_and_source_edits(self):
        with tempfile.TemporaryDirectory() as directory:
            repo = Path(directory)
            subprocess.run(['git', 'init', '-q', str(repo)], check=True)
            (repo / '.microvm.d').mkdir()
            (repo / '.microvm.d/config.toml').write_text('dependencies = ["requirements.txt"]\n[hooks]\nbase = "base.sh"\n')
            lock = repo / 'requirements.txt'
            hook = repo / '.microvm.d/base.sh'
            lock.write_text('one')
            hook.write_text('echo first')
            profile = self.config.load(repo)
            initial = self.config.fingerprint(profile)
            (repo / 'app.py').write_text('ordinary code')
            self.assertEqual(initial, self.config.fingerprint(profile))
            lock.write_text('two')
            self.assertEqual(initial, self.config.fingerprint(profile))
            lock.write_text('one')
            hook.write_text('echo second')
            self.assertEqual(initial, self.config.fingerprint(profile))
            lock.unlink()
            self.assertEqual(initial, self.config.fingerprint(self.config.load(repo)))

    def test_matching_environments_share_a_key_across_repositories(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            profiles = []
            for name in ('one', 'two'):
                repo = root / name
                repo.mkdir()
                subprocess.run(['git', 'init', '-q', str(repo)], check=True)
                (repo / '.microvm.d').mkdir()
                (repo / 'requirements.txt').write_text('same-dependency==1\n')
                packages = '["curl", "git"]' if name == 'one' else '["git", "curl", "git"]'
                (repo / '.microvm.d/config.toml').write_text(
                    'packages = ' + packages + '\ndependencies = ["requirements.txt"]\n'
                    '[hooks]\nbase = "base.sh"\nsetup = "setup.sh"\n')
                (repo / '.microvm.d/base.sh').write_text('echo same-base\n')
                (repo / '.microvm.d/setup.sh').write_text('echo ' + name)
                profiles.append(self.config.load(repo))
            first, second = profiles
            second['vm']['cpus'] = 4
            second['vm']['memory_mib'] = 8192
            self.assertEqual(self.config.fingerprint(first), self.config.fingerprint(second))
            second['packages'].append('make')
            self.assertNotEqual(self.config.fingerprint(first), self.config.fingerprint(second))

    def test_launcher_output_edits_do_not_invalidate_prepared_dependencies(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            repo = root / 'repo'
            subprocess.run(['git', 'init', '-q', str(repo)], check=True)
            helper = root / 'helper'
            shutil.copytree(ROOT / 'microvm_helper', helper)
            spec = importlib.util.spec_from_file_location('copied_config', helper / 'config.py')
            copied = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(copied)
            profile = copied.load(repo)
            initial = copied.fingerprint(profile)
            launcher = helper / 'launcher.sh'
            launcher.write_text(launcher.read_text().replace('Worker:', 'Development worker:'))
            self.assertEqual(initial, copied.fingerprint(profile))

    def test_default_disk_is_20_gib_and_disk_overrides_select_different_bases(self):
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as directory:
            repo = Path(directory)
            subprocess.run(['git', 'init', '-q', str(repo)], check=True)
            profile = self.config.load(repo)
            self.assertEqual(profile['vm']['disk_gib'], 20)
            with patch.dict(os.environ, VM_DISK_GIB='20'):
                initial = self.config.fingerprint(profile)
            with patch.dict(os.environ, VM_DISK_GIB='40'):
                self.assertNotEqual(initial, self.config.fingerprint(profile))
                self.assertEqual(self.config.load(repo)['vm']['disk_gib'], 40)
            for invalid in ('0', '015', '-1', 'bad', '2048'):
                with self.subTest(invalid=invalid), patch.dict(os.environ, VM_DISK_GIB=invalid):
                    with self.assertRaises(ValueError):
                        self.config.load(repo)
            self.assertEqual(tomllib.loads(self.config.DEFAULT)['vm']['disk_gib'], 20)

    def test_extra_repo_changes_do_not_invalidate_the_base(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            primary, extra = root / 'primary', root / 'extra'
            primary.mkdir()
            extra.mkdir()
            for repo in (primary, extra):
                subprocess.run(['git', 'init', '-q', str(repo)], check=True)
                subprocess.run(['git', '-C', str(repo), '-c', 'user.name=Fixture',
                                '-c', 'user.email=f@example.invalid', 'commit', '--allow-empty', '-qm', 'initial'], check=True)
            (primary / '.microvm.d').mkdir()
            (primary / '.microvm.d/config.toml').write_text(
                '[repositories]\nextra = "../extra"\n[hooks]\nbase = "base.sh"\n')
            (primary / '.microvm.d/base.sh').write_text('echo build-extra\n')
            executable = extra / 'build.sh'
            executable.write_text('#!/bin/sh\necho build\n')
            executable.chmod(0o644)
            profile = self.config.load(primary)
            initial = self.config.fingerprint(profile)
            executable.chmod(0o755)
            self.assertEqual(initial, self.config.fingerprint(profile))
            executable.write_text('changed source')
            self.assertEqual(initial, self.config.fingerprint(profile))

    def test_linked_worktrees_share_project_base_and_sibling_repo_is_resolved(self):
        with tempfile.TemporaryDirectory() as directory:
            repo = Path(directory) / 'primary'
            repo.mkdir()
            subprocess.run(['git', 'init', '-q', str(repo)], check=True)
            subprocess.run(['git', '-C', str(repo), '-c', 'user.name=Fixture',
                            '-c', 'user.email=fixture@example.invalid', 'commit', '--allow-empty', '-qm', 'initial'], check=True)
            linked = Path(directory) / 'linked'
            subprocess.run(['git', '-C', str(repo), 'worktree', 'add', '-qb', 'linked', str(linked)], check=True)
            self.assertEqual(self.config.fingerprint(self.config.load(repo)),
                             self.config.fingerprint(self.config.load(linked)))
            (linked / '.microvm.d').mkdir()
            (linked / '.microvm.d/config.toml').write_text('[repositories]\nother = "../primary"\n')
            self.assertEqual(self.config.load(linked)['repositories'], {'other': str(repo)})

    def test_plain_repo_has_no_optional_tools_or_credentials(self):
        spec = importlib.util.spec_from_file_location('config', ROOT / 'microvm_helper/config.py')
        config = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(config)
        with tempfile.TemporaryDirectory() as directory:
            repo = Path(directory) / 'repo'
            repo.mkdir()
            subprocess.run(['git', 'init', '-q', str(repo)], check=True)
            profile = config.load(repo)
            self.assertEqual(profile['packages'], [])
            for flag in ('docker', 'codex', 'tern', 'github_auth', 'codex_auth'):
                self.assertIs(profile[flag], False)
            self.assertEqual(profile['repositories'], {})

    def test_cli_init_is_nondestructive_and_portable(self):
        with tempfile.TemporaryDirectory() as directory:
            repo = Path(directory) / 'my project'
            repo.mkdir()
            subprocess.run(['git', 'init', '-q', str(repo)], check=True)
            result = subprocess.run([str(ROOT / 'microvm'), 'init'], cwd=repo,
                                    capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            path = repo / '.microvm.d/config.toml'
            original = path.read_bytes()
            repeat = subprocess.run([str(ROOT / 'microvm'), 'init'], cwd=repo,
                                    capture_output=True, text=True)
            self.assertNotEqual(repeat.returncode, 0)
            self.assertEqual(path.read_bytes(), original)
            result = subprocess.run([str(ROOT / 'microvm'), 'config'], cwd=repo,
                                    capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertFalse((repo / '.local').exists())

    def test_prompt_option_text_does_not_become_an_option_or_help_request(self):
        with tempfile.TemporaryDirectory() as directory:
            repo = Path(directory)
            subprocess.run(['git', 'init', '-q', str(repo)], check=True)
            (repo / '.microvm.d').mkdir()
            (repo / '.microvm.d/config.toml').write_text('codex = true\n')
            state = repo / 'state'
            key = self.config.fingerprint(self.config.load(repo))
            (state / 'bases' / key / 'base-image').mkdir(parents=True)
            tools = repo / 'tools'
            tools.mkdir()
            (tools / 'uname').write_text('#!/bin/sh\necho Unsupported\n')
            (tools / 'uname').chmod(0o700)
            for prompt in ('--repo', '--help', '-h'):
                with self.subTest(prompt=prompt):
                    result = subprocess.run([str(ROOT / 'microvm'), 'run', 'worker', '--prompt', prompt],
                                            cwd=repo, env=dict(os.environ, MICROVM_STATE_DIR=str(state),
                                                               PATH=str(tools) + os.pathsep + os.environ['PATH']),
                                            capture_output=True, text=True)
                    self.assertNotIn('--repo needs', result.stderr)
                    self.assertIn('✗ x86_64 Linux', result.stderr)
                    self.assertNotIn('Host prerequisites', result.stdout)

    def test_existing_worker_run_outside_git_uses_saved_profile(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            worker = root / 'state/instances/existing'
            worker.mkdir(parents=True)
            from test_launcher import profile
            (worker / 'profile.json').write_text(json.dumps(profile(root)))
            (worker / 'ready').touch()
            tools = root / 'tools'
            tools.mkdir()
            (tools / 'uname').write_text('#!/bin/sh\necho Unsupported\n')
            (tools / 'uname').chmod(0o700)
            result = subprocess.run([str(ROOT / 'microvm'), 'run', 'existing'], cwd=root,
                                    env=dict(os.environ, MICROVM_STATE_DIR=str(root / 'state'),
                                             PATH=str(tools) + os.pathsep + os.environ['PATH']),
                                    capture_output=True, text=True)
            # It should reach host preflight, rather than requiring the old checkout.
            self.assertNotIn('rev-parse', result.stderr)
            self.assertIn('microvm:', result.stderr)
            self.assertIn('✗ x86_64 Linux', result.stderr)
            self.assertNotIn('No matching dependency base', result.stderr)


if __name__ == '__main__':
    unittest.main()
