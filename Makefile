.PHONY: test check

test check:
	@for script in microvm_helper/launcher.sh install.sh examples/almanac/.microvm.d/base.sh examples/job-hunter/.microvm.d/base.sh; do bash -n "$$script" || exit; done
	python3 -m unittest discover -s tests -p 'test_*.py'
	python3 tests/tern_checks.py
