import json
from pathlib import Path
import tempfile
import unittest

from test_launcher import shell


class NetworkTests(unittest.TestCase):
    def test_interleaved_starts_allow_host_replies_for_both_workers(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            tools = root / 'tools'
            tools.mkdir()
            (tools / 'ip').write_text(
                '#!/bin/sh\nif [ "$1" = -j ]; then echo "[]"; else exit 1; fi\n')
            (tools / 'ip').chmod(0o700)
            (root / 'insert.py').write_text('''import json, sys
from pathlib import Path
path = Path(sys.argv[1])
rules = json.loads(path.read_text()) if path.exists() else []
args = sys.argv[2:]
rules.insert(int(args[0]) - 1, args[1:])
path.write_text(json.dumps(rules))
''')
            result = shell('''export PATH="$repo/tools:$PATH"
sudo() {
    if [[ $1 == iptables && ${3:-} == -I && ${4:-} == INPUT ]]; then
        "$python" "$repo/insert.py" "$repo/rules.json" "${@:5}"
        if [[ $tap == mvfc1 && ${!#} == ACCEPT ]]; then
            (use_slot 2; network_up)
        fi
    fi
    return 0
}
use_slot 1
network_up
''', root)
            self.assertEqual(result.returncode, 0, result.stderr)
            rules = json.loads((root / 'rules.json').read_text())
            for tap in ('mvfc1', 'mvfc2'):
                own = [rule for rule in rules if tap in rule]
                self.assertEqual(len(own), 2, rules)
                self.assertEqual(own[0][-1], 'ACCEPT', rules)
                self.assertIn('ESTABLISHED,RELATED', own[0])
                self.assertEqual(own[1][-1], 'REJECT', rules)
