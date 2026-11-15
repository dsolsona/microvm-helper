import os
from pathlib import Path
import subprocess
import tempfile
import unittest

from test_launcher import ROOT


class InstallationTests(unittest.TestCase):
    def test_symlinked_command_runs_outside_repo_and_never_overwrites_other_programs(self):
        with tempfile.TemporaryDirectory(prefix='microvm install ') as directory:
            target = Path(directory) / 'bin'
            command = ['bash', str(ROOT / 'install.sh'), str(target)]
            result = subprocess.run(command, capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            result = subprocess.run([str(target / 'microvm'), '--help'], cwd=directory,
                                    capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn('Usage:', result.stdout)
            self.assertEqual(subprocess.run(command, capture_output=True).returncode, 0)
            (target / 'microvm').unlink()
            (target / 'microvm').write_text('existing command')
            self.assertNotEqual(subprocess.run(command, capture_output=True).returncode, 0)
            self.assertEqual((target / 'microvm').read_text(), 'existing command')


if __name__ == '__main__':
    unittest.main()
