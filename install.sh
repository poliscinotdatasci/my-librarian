#!/bin/bash
# Installs My Librarian on a Mac. Options are passed on to `lit setup` (see `lit setup --help`).
set -euo pipefail
SOURCE="${MY_LIBRARIAN_SOURCE:-https://github.com/poliscinotdatasci/my-librarian/archive/refs/heads/main.tar.gz}"

if [ "$(uname)" != Darwin ] || [ "$(sysctl -n hw.optional.arm64 2>/dev/null)" != 1 ] || [ "$(sw_vers -productVersion | cut -d. -f1)" -lt 14 ]; then
  echo "My Librarian needs a Mac with Apple silicon and macOS 14 or later."; exit 1
fi
export PATH="$HOME/.local/bin:$PATH"
if ! command -v uv >/dev/null; then
  echo "Installing uv (Python package manager, https://docs.astral.sh/uv/)…"
  curl -LsSf https://astral.sh/uv/install.sh | sh
fi
uv tool install --force --reinstall-package my-librarian --refresh-package my-librarian --python 3.13 "my-librarian[app] @ $SOURCE"
"$(uv tool dir --bin)/lit" setup "$@"
uv tool update-shell >/dev/null 2>&1 || true
