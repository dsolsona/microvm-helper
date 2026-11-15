import json
import os
from pathlib import Path
import subprocess
import tarfile
import tempfile
import unittest

from test_launcher import ROOT, profile


class SnapshotTests(unittest.TestCase):
    def test_multiple_dirty_repos_resume_copy_and_collect_independently(self):
        with tempfile.TemporaryDirectory(prefix='microvm-snapshots-') as directory:
            root = Path(directory)
            primary, sibling, guest, tools, state = (root / x for x in ('primary', 'sibling', 'guest', 'tools', 'state'))
            for path in (primary, sibling, guest, tools, state):
                path.mkdir()
            heads = {}
            for repo in (primary, sibling):
                def git(*args):
                    return subprocess.check_output(['git', '-C', str(repo), *args], text=True).strip()
                git('init', '-q')
                git('config', 'user.name', 'Snapshot fixture')
                git('config', 'user.email', 'fixture@example.invalid')
                (repo / '.gitignore').write_text('.env\n')
                (repo / 'tracked.txt').write_text(repo.name)
                (repo / 'deleted.txt').write_text('delete me')
                git('add', '.')
                git('commit', '-qm', repo.name)
                heads[repo.name] = git('rev-parse', 'HEAD')
                (repo / 'tracked.txt').write_text(repo.name + ' dirty')
                (repo / 'deleted.txt').unlink()
                (repo / 'new file.txt').write_text('untracked')
                (repo / '.env').write_text('must stay on host')
            (tools / 'ssh').write_text('''#!/usr/bin/env python3
import os, subprocess, sys
home = os.environ['GUEST_HOME']
args = sys.argv[3:]
assert args.pop(0) == 'dev', args
command = ' '.join(args).replace('/home/dev', home)
program = sys.stdin.read().replace('/home/dev', home)
env = dict(os.environ, HOME=home)
sys.exit(subprocess.run(['bash', '-c', command], input=program, text=True, env=env, cwd=home).returncode)
''')
            (tools / 'scp').write_text('''#!/usr/bin/env python3
import os, shutil, sys
home = os.environ['GUEST_HOME']
args = sys.argv[3:]
if os.environ.get('FAIL_SHARED_COPY') and '/snapshots/shared/' in args[0]:
    sys.exit(42)
destination = args[-1].replace('dev:/home/dev', home)
for source in args[:-1]:
    shutil.copy(source.replace('dev:/home/dev', home), destination)
''')
            (tools / 'tmux').write_text('#!/bin/sh\nexit 1\n')
            for tool in tools.iterdir():
                tool.chmod(0o700)
            settings = profile(primary, repositories={'shared': str(sibling)})
            env = dict(os.environ, MICROVM_PROFILE=json.dumps(settings), MICROVM_STATE_DIR=str(state),
                       GUEST_HOME=str(guest), FAIL_SHARED_COPY='1',
                       PATH=str(tools) + os.pathsep + os.environ['PATH'])
            program = '''source "$1"
name=fixture
copy_checkout
collect
'''
            result = subprocess.run(['bash', '-c', program, 'test', str(ROOT / 'microvm_helper/launcher.sh')],
                                    env=env, capture_output=True, text=True, timeout=20)
            self.assertEqual(result.returncode, 42, result.stderr)
            self.assertTrue((guest / 'workspace/.git').is_dir())
            self.assertFalse((guest / 'repos/shared').exists())
            snapshot = state / 'snapshots/workspace'
            original = {path.name: path.read_bytes() for path in snapshot.iterdir()}
            (primary / 'tracked.txt').write_text('later host edit')
            subprocess.run(['git', '-C', str(primary), 'add', 'tracked.txt'], check=True)
            subprocess.run(['git', '-C', str(primary), 'commit', '-qm', 'later host commit'], check=True)
            env.pop('FAIL_SHARED_COPY')
            result = subprocess.run(['bash', '-c', program, 'test', str(ROOT / 'microvm_helper/launcher.sh')],
                                    env=env, capture_output=True, text=True, timeout=20)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(original, {path.name: path.read_bytes() for path in snapshot.iterdir()})
            for label, target, expected in (('workspace', guest / 'workspace', 'primary'),
                                             ('shared', guest / 'repos/shared', 'sibling')):
                work = target / '.worktrees/codex'
                self.assertEqual((work / 'tracked.txt').read_text(), expected + ' dirty')
                self.assertEqual((work / 'new file.txt').read_text(), 'untracked')
                self.assertFalse((work / 'deleted.txt').exists())
                self.assertFalse((work / '.env').exists())
                self.assertTrue((target / '.git').is_dir())
                status = subprocess.check_output(['git', '-C', str(target), 'status', '--porcelain'], text=True)
                self.assertNotIn('.worktrees', status)
                results = next(state.glob('results.*')) / label
                self.assertEqual((results / 'base.txt').read_text().strip(), heads[expected])
                self.assertIn('dirty', (results / 'changes.patch').read_text())
                with tarfile.open(results / 'untracked.tar.gz') as archive:
                    self.assertIn('new file.txt', archive.getnames())
                    self.assertNotIn('.env', archive.getnames())


if __name__ == '__main__':
    unittest.main()
