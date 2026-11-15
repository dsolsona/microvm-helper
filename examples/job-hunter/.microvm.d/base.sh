#!/usr/bin/env bash
set -euo pipefail
# Replace this with your project's setup command. Homes are wiped from the base:
# keep reusable dependencies in /opt or Docker cache volumes, not ~/.cache/.venv.
printf 'Guest workspace: %s\nAdd project dependency setup to .microvm.d/base.sh.\n' "$MICROVM_WORKSPACE"
