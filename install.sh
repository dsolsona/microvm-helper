#!/usr/bin/env bash
# Link the relocatable checkout onto PATH; no sudo, downloads or repository writes.
set -euo pipefail
root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)
destination=${1:-$HOME/.local/bin}
mkdir -p -- "$destination"
target=$destination/microvm
if [[ -e $target || -L $target ]]; then
    if [[ -L $target && $(readlink -f -- "$target") == "$root/microvm" ]]; then
        printf 'Already linked: %s\n' "$target"
        exit 0
    fi
    printf 'Refusing to overwrite %s; choose another bin directory.\n' "$target" >&2
    exit 1
fi
ln -s -- "$root/microvm" "$target"
printf 'Installed %s -> %s/microvm\nKeep this checkout in place and add %s to PATH.\n' "$target" "$root" "$destination"
