"""Exercise the built distribution through uv, without personal tool directories."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile

ROOT = Path(__file__).resolve().parents[1]


class UVInstallationTests(unittest.TestCase):
    def test_built_tool_works_without_checkout_or_system_python(self):
        with tempfile.TemporaryDirectory(prefix='microvm-uv-install-') as directory:
            root = Path(directory)
            source = root / 'source checkout'
            shutil.copytree(ROOT, source, ignore=shutil.ignore_patterns(
                '.git', '.local', '.venv', 'dist', '__pycache__', '*.pyc', '.baseline.json'))
            env = dict(os.environ, UV_TOOL_DIR=str(root / 'tools'),
                       UV_TOOL_BIN_DIR=str(root / 'bin'), UV_CACHE_DIR=str(root / 'cache'),
                       UV_PYTHON_DOWNLOADS='never', UV_NO_CONFIG='1',
                       MICROVM_STATE_DIR=str(root / 'state'))
            def run(*args, **kwargs):
                result = subprocess.run(args, env=env, capture_output=True, text=True,
                                        timeout=60, **kwargs)
                self.assertEqual(result.returncode, 0, result.stderr)
                return result.stdout

            run('uv', 'build', '--offline', '--out-dir', str(root / 'dist'), str(source))
            wheel, = (root / 'dist').glob('*.whl')
            with zipfile.ZipFile(wheel) as archive:
                for asset in ('cli.py', 'config.py', 'help.py', 'launcher.sh', 'proxy.py', 'proxy_guest.py',
                              'tern.py', 'tern_guest.py'):
                    self.assertIn('microvm_helper/' + asset, archive.namelist())
                metadata = archive.read('microvm_helper-0.1.0.dist-info/METADATA').decode()
                self.assertNotIn('Requires-Dist:', metadata)
                self.assertTrue(any(name.endswith('/licenses/NOTICE') for name in archive.namelist()))
            run('uv', 'tool', 'install', '--offline', '--python', sys.executable, str(wheel))
            source.rename(root / 'hidden checkout')
            command = str(root / 'bin/microvm')
            poison = root / 'poison'
            poison.mkdir()
            (poison / 'python3').write_text('#!/bin/sh\necho wrong-python >&2\nexit 97\n')
            (poison / 'python3').chmod(0o700)
            (poison / 'tern').write_text('#!/bin/sh\necho "Tern: a multiplexing terminal"\n')
            (poison / 'tern').chmod(0o700)
            env['PATH'] = str(poison) + os.pathsep + env['PATH']
            self.assertIn('Usage:', run(command, '--help', cwd=root))
            self.assertIn('Usage: microvm run', run(command, 'run', '--help', cwd=root))
            self.assertIn('Usage: microvm base', run(command, 'help', 'base', cwd=root))
            self.assertIn('NAME', run(command, 'list', cwd=root))
            self.assertIn('stopped', run(command, 'status', 'absent', cwd=root))
            self.assertFalse((root / 'state').exists())
            repo = root / 'my project'
            repo.mkdir()
            run('git', 'init', '-q', str(repo))
            run(command, 'init', cwd=repo)
            profile = run(command, 'config', cwd=repo)
            self.assertEqual(json.loads(profile)['repo'], str(repo))
            self.assertFalse(json.loads(profile)['codex'])
            python = root / 'tools/microvm-helper/bin/python'
            package = Path(run(str(python), '-c',
                'import pathlib,microvm_helper; print(pathlib.Path(microvm_helper.__file__).parent)',
                cwd=root).strip())
            self.assertTrue(package.is_relative_to(root / 'tools'))
            image = root / 'image'
            image.mkdir()
            env.update(MICROVM_PYTHON=str(python), MICROVM_PROFILE=profile)
            run('bash', '-c', 'source "$1"; check_tern_runtime; sudo() { "$@"; }; validate_image_paths "$2"',
                'test', str(package / 'launcher.sh'), str(image), cwd=root)
            self.assertFalse((repo / '.local').exists())
            run('uv', 'tool', 'uninstall', 'microvm-helper')
            self.assertFalse(Path(command).exists())
            run('uv', 'tool', 'install', '--offline', '--python', sys.executable,
                str(root / 'hidden checkout'))
            (root / 'hidden checkout').rename(root / 'moved again')
            self.assertIn('Usage:', run(command, '--help', cwd=root))
            self.assertIn('NAME', run(command, 'list', cwd=root))
            run('uv', 'tool', 'uninstall', 'microvm-helper')
            run('uv', 'tool', 'install', '--offline', '--editable', '--python', sys.executable,
                str(root / 'moved again'))
            editable_package = run(str(python), '-c',
                'import microvm_helper; print(microvm_helper.__file__)', cwd=root).strip()
            self.assertTrue(Path(editable_package).is_relative_to(root / 'moved again'))
            self.assertIn('Usage:', run(command, '--help', cwd=root))
            run('uv', 'tool', 'uninstall', 'microvm-helper')


if __name__ == '__main__':
    unittest.main()
