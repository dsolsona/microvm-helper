from pathlib import Path
import tempfile
import unittest

from test_launcher import shell


class PrerequisiteTests(unittest.TestCase):
    def test_successful_checklists_do_not_prompt_for_sudo_or_create_state(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            result = shell('''uname() { if [[ $1 == -s ]]; then echo Linux; else echo x86_64; fi; }
command() { if [[ $1 == -v ]]; then return 0; fi; builtin command "$@"; }
test() {
    case "$*" in
        '-r /dev/kvm -a -w /dev/kvm'|'-e /dev/net/tun') return 0 ;;
        *) builtin test "$@" ;;
    esac
}
check_cgroup() { :; }
check_forwarding() { :; }
check_kvm() { :; }
sudo() { echo 'unexpected sudo invocation' >&2; return 99; }
check''', root)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn('✓ KVM API supports VM creation', result.stdout)
            self.assertIn('Host prerequisites passed', result.stdout)
            self.assertNotIn('✗', result.stdout)
            self.assertFalse((root / 'state').exists())

    def test_checklists_show_passing_and_missing_requirements_without_creating_state(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            result = shell('''command() {
    if [[ $* == '-v unsquashfs' ]]; then return 1; fi
    builtin command "$@"
}
check''', root)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn('✓', result.stdout)
            self.assertIn('✗', result.stdout)
            self.assertIn('unsquashfs', result.stdout)
            self.assertIn('IPv4 forwarding', result.stdout)
            self.assertIn('cgroup v2', result.stdout)
            self.assertNotIn('Host prerequisites passed', result.stdout)
            self.assertFalse((root / 'state').exists())
