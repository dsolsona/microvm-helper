import os
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
COMMANDS = ('init', 'config', 'check', 'base', 'bases', 'setup', 'run', 'list',
            'status', 'start', 'ssh', 'codex', 'stop', 'collect', 'delete', 'help')


class HelpTests(unittest.TestCase):
    def invoke(self, directory, *args):
        return subprocess.run([str(ROOT / 'microvm'), *args], cwd=directory,
                              env=dict(os.environ, MICROVM_STATE_DIR=str(directory / 'state'),
                                       MICROVM_PROFILE='invalid-json'),
                              capture_output=True, text=True, timeout=10)

    def test_global_help_lists_commands_and_first_use_without_creating_state(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for args in ((), ('--help',), ('-h',), ('help',)):
                with self.subTest(args=args):
                    result = self.invoke(root, *args)
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertIn('Usage:', result.stdout)
                    for command in COMMANDS:
                        self.assertIn(command, result.stdout)
                    self.assertIn('microvm init', result.stdout)
                    self.assertIn('microvm base', result.stdout)
                    self.assertIn('microvm run', result.stdout)
                    self.assertEqual(list(root.iterdir()), [])

    def test_each_command_has_specific_help_before_loading_profiles_or_vm_state(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            # Help must also work in an invalid project.
            (root / '.microvm.d').mkdir()
            (root / '.microvm.d/config.toml').write_text('invalid = [')
            for command in COMMANDS:
                for args in ((command, '--help'), (command, '-h'), ('help', command)):
                    with self.subTest(args=args):
                        result = self.invoke(root, *args)
                        self.assertEqual(result.returncode, 0, result.stderr)
                        self.assertIn(f'Usage: microvm {command}', result.stdout)
                        self.assertIn('Examples:', result.stdout)
                        self.assertIn('-h, --help', result.stdout)
                        self.assertFalse((root / 'state').exists())

    def test_run_help_after_name_and_options_explains_shell_codex_and_reconnection(self):
        with tempfile.TemporaryDirectory() as directory:
            result = self.invoke(Path(directory), 'run', 'worker', '--repo', '/absent', '--help')
            self.assertEqual(result.returncode, 0, result.stderr)
            for text in ('[NAME]', '--repo', '--prompt', 'codex = true',
                         'microvm base', 'microvm ssh', 'microvm codex'):
                self.assertIn(text, result.stdout)

    def test_unknown_commands_and_invalid_help_usage_point_to_help(self):
        with tempfile.TemporaryDirectory() as directory:
            for args in (('typo',), ('typo', '--help'), ('help', 'typo'),
                         ('help', 'run', 'extra'), ('run', '--typo')):
                with self.subTest(args=args):
                    result = self.invoke(Path(directory), *args)
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn('--help', result.stderr)
                    self.assertNotIn('rev-parse', result.stderr)


if __name__ == '__main__':
    unittest.main()
